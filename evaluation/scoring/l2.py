"""One bounded evidence judgment, without per-case plans or alignment caches."""
from __future__ import annotations
import math
import random
import re
import tempfile
from pathlib import Path
from .. import common
from ..execution import rendering, l2_worker
from ..generation import native_api
from .l2_evidence import table_summary, runtime_profile, compare_states, bounded, compact


RUBRIC = ('Displayed values, labels, units, and data mappings must agree with the submitted table. '
          'Aggregation and missing-value handling must follow the task. '
          'Dynamic interactions explicitly required by the task must work.')


def validate_judgment(value):
    if not isinstance(value, dict) or set(value) != {'interaction_required_by_query', 'structure', 'data_fidelity', 'interaction'}:
        raise common.APIError('Invalid L2 judgment fields')
    required = value['interaction_required_by_query']
    if type(required) is not bool:
        raise common.APIError('Invalid L2 interaction_required_by_query')
    for name in ('structure', 'data_fidelity', 'interaction'):
        row = value[name]
        if name == 'interaction' and not required:
            if row is not None:
                raise common.APIError('Non-interactive task requires interaction=null')
            continue
        if not isinstance(row, dict) or set(row) != {'score', 'reason'}:
            raise common.APIError('Invalid L2 dimension: ' + name)
        score = row['score']
        if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1 or not isinstance(row['reason'], str) or not row['reason'].strip():
            raise common.APIError('Invalid L2 score/reason: ' + name)
    weights = {'structure': .30, 'data_fidelity': .50, 'interaction': .20} if required else {'structure': .375, 'data_fidelity': .625}
    return {
        'status': 'complete',
        'score': 100 * sum(value[k]['score'] * w for k, w in weights.items()),
        'weights': weights,
        'interaction_required_by_query': required,
        'structure': value['structure'],
        'data_fidelity': value['data_fidelity'],
        'interaction': value['interaction'],
    }


def response_format():
    dimension = {
        'type': 'object',
        'properties': {
            'score': {'type': 'number', 'minimum': 0, 'maximum': 1},
            'reason': {'type': 'string'},
        },
        'required': ['score', 'reason'],
        'additionalProperties': False,
    }
    properties = {
        'interaction_required_by_query': {'type': 'boolean'},
        'structure': {'$ref': '#/$defs/dimension'},
        'data_fidelity': {'$ref': '#/$defs/dimension'},
        'interaction': {'anyOf': [{'$ref': '#/$defs/dimension'}, {'type': 'null'}]},
    }
    return {
        'type': 'json_schema',
        'name': 'l2_judgment',
        'strict': True,
        'schema': {
            'type': 'object',
            '$defs': {'dimension': dimension},
            'properties': properties,
            'required': list(properties),
            'additionalProperties': False,
        },
    }


def perturbations(code, table, baseline, image):
    experiments = []
    if len(table) >= 4:
        experiments.append(('drop_rows', [r for i,r in enumerate(table) if i % 5 != 0]))
    shuffled = list(table); random.Random(0).shuffle(shuffled)
    experiments.append(('shuffle_rows', shuffled))
    results = []
    with tempfile.TemporaryDirectory(prefix='widevis-l2-perturb-') as temp:
        for name, rows in experiments:
            try:
                spec = rendering.render(code, rows, Path(temp) / name, image=image, spec_only=True)
                observed = l2_worker.probe(spec, image, max_states=1)
                diff = compare_states(baseline, observed['states'][0])
                results.append({'experiment':name, 'input_rows':len(rows), **diff})
            except common.SubmissionError as exc:
                results.append({'experiment':name, 'status':'inconclusive', 'error':str(exc)[-1200:]})
    return {'interpretation':'Observations only; no automatic hardcode/ordering penalty', 'experiments':results}


def calculation_evidence(code, table, spec, image, budget=6000):
    try:
        with tempfile.TemporaryDirectory(prefix='widevis-l2-calculation-') as temp:
            destination = Path(temp)
            replay = rendering.render(code,table,destination,image=image,spec_only=True,capture_calculation=True)
            if replay != spec:
                return {'status':'inconclusive','frames':[],'reason':'Replayed spec differs from the scored spec; samples cannot be attributed to that chart'}
            captured = common.strict_json((destination / 'calculation.json').read_text())
            result = bounded(captured,budget)
            for frame in result['frames']:
                frame['sampled_rows']=len(frame['samples'])
                frame['truncated']=frame['sampled_rows']<frame['row_count']
            return result
    except common.SubmissionError as exc:
        return {'status':'inconclusive','frames':[],'reason':str(exc)[-1000:]}


def input_budget(payload, limit=260000):
    try:
        import tiktoken
    except ImportError as exc:
        raise common.SetupError('Install host dependencies: python -m pip install -r evaluation/requirements.txt') from exc
    text = compact({'input':payload['input'],'text':payload['text']})
    tokens = len(tiktoken.get_encoding('o200k_base').encode(text, disallowed_special=()))
    return {'limit_tokens':limit, 'estimated_tokens':tokens + 1024, 'allowance_tokens':1024,
            'tokenizer':'o200k_base', 'within_budget':tokens + 1024 <= limit}


def score_l2(description, table, spec, *, code, config, output=None):
    report = {'status': 'incomplete', 'score': None}
    try:
        settings = config.get('l2', {})
        chart = {'spec': spec, 'coverage': {'complete': True, 'chars': len(compact(spec))}}
        summary = table_summary(table, spec, settings.get('table_chars', 6000))
        observed = l2_worker.probe(spec, config['docker_image'], settings.get('max_states', 6))
        profile = runtime_profile(observed, spec, settings.get('probe_chars', 24000))
        if observed['states'][0].get('error'):
            raise common.SetupError('L2 default-state observation failed: ' + observed['states'][0]['error'])
        calculation = calculation_evidence(code, table, spec, config['docker_image'], settings.get('table_chars', 6000))
        mutations = bounded(perturbations(code, table, observed['states'][0], config['docker_image']), settings.get('perturbation_chars', 6000))
        evidence = {
            'task': {
                'id': description['id'],
                'query': description['query'],
                'attributes': description['attributes'],
                'rubric': RUBRIC,
                'chart_code': {'text': code, 'total_chars': len(code), 'shown_chars': len(code), 'truncated': False},
            },
            'table': summary,
            'chart': chart,
            'probe': profile,
            'perturbations': mutations,
            'calculation': calculation,
        }
        prompt = (common.ROOT / 'prompts/l2_judge.md').read_text(encoding='utf-8')
        if not prompt.strip():
            raise common.SetupError('Empty prompts/l2_judge.md')
        format_spec = response_format()
        payload = {
            'model': config['judge_model'],
            'input': [{'role': 'system', 'content': prompt}, {'role': 'user', 'content': compact(evidence)}],
            'text': {'format': format_spec},
            'max_output_tokens': 8192,
            'store': False,
        }
        budget = input_budget(payload, settings.get('input_tokens', 260000))
        if not budget['within_budget']:
            raise common.SetupError(f'L2 input exceeds budget: {budget["estimated_tokens"]} estimated tokens > {budget["limit_tokens"]}')
        with tempfile.TemporaryDirectory(prefix='widevis-l2-api-') as scratch:
            body = native_api.api_post('openai', payload, Path(scratch), 'l2_judge', config=config)
        report = validate_judgment(common.strict_json(native_api.response_text(body, common.APIError)))
    except common.BillingError:
        report['error'] = 'billing_exhausted; stopped without retrying the run'
        raise
    except (common.SetupError, common.APIError, OSError, ValueError, TypeError, KeyError) as exc:
        report['error'] = type(exc).__name__ + ': ' + str(exc)
    return report
