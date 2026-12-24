"""Batch-only accounting. A temporary journal survives case retries and Agent termination."""
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
import json

# USD per million input, cached input and output tokens. Standard synchronous rates.
# https://developers.openai.com/api/docs/pricing
# https://api-docs.deepseek.com/quick_start/pricing/
OPENAI = {
    'gpt-6-luna': (('0.10', '0.01', '0.50'), ('0.20', '0.02', '0.75')),
    'gpt-6.2-sol': (('2', '0.10', '10'), ('4', '0.20', '15')),
}
DEEPSEEK = {'deepseek-v4-pro': ('1.32', '0.044', '3.96'), 'deepseek-flash': ('0.3', '0.006', '1.2')}
SEARCH = {'openai': '0.01', 'deepseek': '0.00075'}
STAGES = ('generation', 'search', 'L2', 'L3')
FIELDS = ('calls', 'input_tokens', 'cached_tokens', 'output_tokens', 'reasoning_tokens',
          'total_tokens', 'known_usd', 'unknown_cost_calls')
# Batches run sequentially. Agent tool threads share their worker's journal.
journal = None


@contextmanager
def track(path):
    global journal
    previous, journal = journal, path
    try:
        yield
    finally:
        journal = previous


def rates(provider, model, inputs):
    if provider == 'openai' and model in OPENAI:
        return OPENAI[model][inputs > 272000]
    if provider == 'deepseek' and model in DEEPSEEK:
        now = datetime.now(timezone.utc)
        peak = now.weekday() < 5 and (1 <= now.hour < 4 or 6 <= now.hour < 10)
        return [Decimal(x) / (1 if peak else 2) for x in DEEPSEEK[model]]


def measure(stage, provider, model, body, calls=1):
    u = body.get('usage') or {}
    inputs = u.get('input_tokens', u.get('prompt_tokens'))
    outputs = u.get('output_tokens', u.get('completion_tokens'))
    cached = (u.get('input_tokens_details') or u.get('prompt_tokens_details') or {}).get(
        'cached_tokens', u.get('prompt_cache_hit_tokens')) or 0
    reasoning = (u.get('output_tokens_details') or u.get('completion_tokens_details') or {}).get('reasoning_tokens')
    cost = None
    if stage == 'search':
        if provider in SEARCH and not body.get('error'):
            cost = Decimal(SEARCH[provider]) * calls
    elif inputs is not None and outputs is not None and 0 <= cached <= inputs:
        prices = rates(provider, model, inputs)
        if prices:
            cost = sum(Decimal(price) * count for price, count in
                       zip(prices, (inputs - cached, cached, outputs))) / 1000000
    return dict(stage=stage, provider=provider, model=model, calls=calls, input_tokens=inputs,
                cached_tokens=cached if inputs is not None else None, output_tokens=outputs,
                reasoning_tokens=reasoning, total_tokens=u.get('total_tokens') or (
                    inputs + outputs if inputs is not None and outputs is not None else None),
                known_usd=format(cost, '.9f') if cost is not None else None,
                unknown_cost_calls=calls if cost is None else 0)


def append(event):
    with journal.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(event) + '\n')


@contextmanager
def request(stage, provider, model, *, native_search=False):
    result = {}
    if journal is None:
        yield result
        return
    # One in-flight request per worker. Keep an unmatched start if the worker is killed.
    pending = dict(stage=stage, provider=provider, model=model)
    append({'start': pending})
    try:
        yield result
    finally:
        try:
            body = result.get('body')
            if hasattr(body, 'model_dump'):
                body = body.model_dump(exclude_none=True)
            if not isinstance(body, dict) or (stage == 'search' and not isinstance(body.get('results'), list)):
                body = {'error': True}
            events = [measure(stage, provider, model, body)]
            if native_search:
                count = sum(isinstance(item, dict) and item.get('type') == 'web_search_call'
                            for item in body.get('output') or [])
                if provider in ('openai', 'deepseek') and isinstance(body.get('output'), list):
                    if count:
                        tool = measure('search', provider, 'web_search', {}, count)
                        if provider == 'deepseek':
                            tool['known_usd'] = '0.000000000'  # Server-side tool included in model fees.
                        events.append(tool)
                else:
                    event = measure('search', provider, 'native_unreported', {'error': True})
                    event['calls'] = None
                    events.append(event)
        except (ValueError, TypeError, AttributeError, ArithmeticError):
            events = [measure(stage, provider, model, {'error': True})]
        append({'finish': events})


def read_events(path):
    pending = []
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if 'start' in event:
                pending.append(event['start'])
            else:
                if pending:
                    pending.pop()
                yield from event['finish']
    for call in pending:
        yield measure(**call, body={'error': True})


def totals(rows):
    result = {}
    for key in FIELDS:
        values = [row[key] for row in rows if row[key] is not None]
        if key == 'known_usd':
            result[key] = format(sum(map(Decimal, values), Decimal(0)), '.9f') if values or not rows else None
        else:
            result[key] = sum(values) if values or not rows else None
    return result


def case_rows(path, case_id, mode):
    groups = defaultdict(list)
    for event in read_events(path):
        groups[event['stage'], event['provider'], event['model']].append(event)
    for (stage, provider, model), events in groups.items():
        yield dict(case_id=case_id, mode=mode, stage=stage, provider=provider, model=model, **totals(events))


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        for mode in (row['mode'], 'all'):
            for stage in (row['stage'], 'total'):
                groups[mode, stage].append(row)
    for mode in [*dict.fromkeys(row['mode'] for row in rows), 'all']:
        for stage in (*STAGES, 'total'):
            yield dict(mode=mode, stage=stage, **totals(groups[mode, stage]))
