"""One final submission from direct generation or the separate native-search runner."""
from __future__ import annotations
import json
import re
import time
from .. import common, config as configuration, usage as accounting, contracts
from . import client, search, native_api as providers


def public_prompts(query, attributes, case_id):
    # Only public query/attributes and prompt templates are read here.
    contracts.validate_attributes(attributes)
    fields = json.dumps(attributes, ensure_ascii=False, indent=2)
    prompts = configuration.load_prompts()
    try:
        user = prompts['user_template'].format(item_id=case_id, nlq=query, attributes=fields)
    except (KeyError, IndexError, ValueError) as exc:
        raise common.SetupError('Invalid user_template placeholders; use {item_id}, {nlq}, {attributes}, and {{ }} for literal braces') from exc
    return prompts['system_prompt'], user


def generation_request(model, query, provider='deepseek', *, attributes, case_id=common.CASE_ID,
                       mode='search', config=None):
    if mode not in {'search', 'no_browse'}:
        raise common.SetupError('Unsupported generation mode: ' + str(mode))
    current = config if config is not None else configuration.load_config()
    settings = configuration.resolve_model_config(current, provider, model)
    system, user = public_prompts(query, attributes, case_id)
    items = [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]
    route = {'model': settings['prefix'] + '/' + model, 'api_base': settings['api_base'],
             'timeout': common.API_TIMEOUT, 'num_retries': 0}
    if mode == 'search':
        payload = search.request(current, settings, model, items, route)
    else:
        payload = client.request(settings, route, items)
    # JSON Object is the direct-generation default. Claude exposes JSON Schema,
    # and Kimi's current Responses documentation does not specify JSON Object.
    # DeepSeek search has a verified commentary-only failure with JSON enabled.
    # The pinned GLM (zai) adapter rejects response_format for glm-5.3.
    canonical = settings['provider']
    json_object = canonical not in {'claude', 'kimi', 'glm'}
    if mode == 'search':
        json_object = json_object and canonical != 'deepseek'
        if canonical == 'gemini':
            json_object = json_object and model.startswith(('gemini-3', 'gemini-4'))
    if json_object:
        payload.setdefault('text', {}).setdefault('format', {'type': 'json_object'})
    payload.setdefault('max_output_tokens', 65536)
    return payload


def _direct(settings, model, payload, output, provider):
    from .client import serializable
    # Both direct modes use the same SDK transport; no local Agent loop runs here.
    wire = {**payload, **client.connection(settings, model, common.API_TIMEOUT)}
    if wire.get('tools') and str(wire.get('model', '')).startswith('openai/'):
        wire.setdefault('stream', True)
    started = time.monotonic()
    attempts = []
    for attempt in range(3):
        try:
            with accounting.request('generation', settings.get('provider', provider), model,
                                    native_search=bool(wire.get('tools') or wire.get('web_search_options') is not None
                                                       or wire.get('extra_body', {}).get('enable_search')
                                                       or wire.get('extra_body', {}).get('tools'))) as call:
                body = serializable(client.invoke(wire))
                call['body'] = body
            common.save_json(output / 'generation_raw_response.json', body)
            attempts.append({'attempt': attempt + 1, 'ok': True})
            if not isinstance(body, dict):
                raise common.APIError('Provider returned a non-object response')
            common.save_json(output / 'generation_api.json', {
                'provider': provider, 'requested_model': model, 'actual_model': body.get('model'),
                'api_base': settings['api_base'], 'api_mode': settings['api_mode'],
                'usage': body.get('usage'), 'response_id': body.get('id'),
                'status': body.get('status') or (body.get('choices') or [{}])[0].get('finish_reason'),
                'attempts': attempts, 'elapsed_seconds': round(time.monotonic() - started, 2),
                'response_format': 'LiteLLM normalized response'})
            return body
        except common.APIError as exc:
            if common.is_billing_error(exc):
                raise common.BillingError(str(exc)) from exc
            raise
        except Exception as exc:
            status = getattr(exc, 'status_code', None)
            attempts.append({'attempt': attempt + 1, 'status': status, 'error': str(exc)})
            common.save_json(output / 'generation_api.json', {'provider': provider, 'attempts': attempts})
            if common.is_billing_error(exc):
                raise common.BillingError('Model billing/quota exhausted: ' + str(exc)) from exc
            transient = status == 429 or (isinstance(status, int) and status >= 500) or any(
                name in type(exc).__name__.lower() for name in ['connection', 'timeout'])
            if not transient or attempt == 2:
                raise common.APIError('Model API failed: ' + str(exc)) from exc
            time.sleep(2 ** (attempt + 1))
    raise AssertionError('unreachable')


def finish_deepseek_search(settings, model, payload, body, output):
    """Restore server-side search results and request one final structured response."""
    final_dir = output / 'search_final'
    final_dir.mkdir(exist_ok=True)
    final_payload = dict(payload)
    final_payload.pop('tools', None)
    final_payload.pop('tool_choice', None)
    final_payload['text'] = {'format': {'type': 'json_object'}}
    final_payload['input'] = [*payload['input'], *body['output'], {
        'role': 'user', 'content': 'Using the search results already collected, finish the original task now. '
        'Return one JSON object with data_table, chart_code and sources. '
        'Do not claim values or sources that have not been established.'
    }]
    common.save_json(final_dir / 'generation_request.json', final_payload)
    return _direct(settings, model, final_payload, final_dir, 'deepseek')


def generate_submission(description, *, provider, model, output, config=None, mode='search'):
    config = config if config is not None else configuration.load_config()
    configuration.resolve_models(provider, model, mode, config=config)
    settings = configuration.resolve_model_config(config, provider, model)
    payload = generation_request(model, description['query'], provider, attributes=description['attributes'],
                                case_id=description['id'], mode=mode, config=config)
    common.save_json(output / 'generation_request.json', payload)
    common.save_json(output / 'generation_settings.json', {'provider': provider, 'model': model, 'mode': mode,
                                                         'resolved': settings})
    print(f'Generating with {provider}/{model} ({mode}; up to 15 minutes per request)...', flush=True)
    body = _direct(settings, model, payload, output, provider)
    protocol = 'responses'
    records = providers.search_records(body, protocol=protocol)
    common.save_json(output / 'search_calls.json', records)
    if mode == 'no_browse' and records:
        raise common.APIError('NoBrowse response unexpectedly contains search/grounding records; refusing a contaminated baseline')
    if any(item.get('type') == 'function_call' for item in body.get('output', [])):
        raise common.APIError('Direct generation returned an unresolved client function call; no Agent tool loop runs in this mode')
    for original in body.get('provider_responses') or []:
        if original.get('stop_reason') in {'pause_turn', 'tool_use'}:
            raise common.APIError('Provider requires another tool/API turn; direct generation has not completed')
        content = original.get('content') or []
        for item in content if isinstance(content, list) else []:
            details = item.get('content') if isinstance(item, dict) else None
            if isinstance(item, dict) and item.get('type') == 'web_search_tool_result' and isinstance(details, dict) and details.get('type') == 'web_search_tool_result_error':
                raise common.APIError('Native search failed: ' + str(details.get('error_code')))
    if mode == 'search' and settings['provider'] == 'deepseek' and body.get('status') == 'completed':
        messages = [item for item in body.get('output', []) if item.get('type') == 'message']
        if messages and all(item.get('phase') == 'commentary' for item in messages):
            body = finish_deepseek_search(settings, model, payload, body, output)
    if settings['provider'] == 'deepseek':
        # Keep original response artifacts; filter explicit commentary only for DeepSeek.
        messages = [item for item in body.get('output', [])
                    if item.get('type') == 'message' and item.get('role') == 'assistant']
        if body.get('status') == 'completed' and messages and all(
                item.get('phase') == 'commentary' for item in messages):
            raise common.SubmissionError('Response contains only intermediate commentary; no final answer')
        body = {**body, 'output': [item for item in body.get('output', [])
                                   if item.get('type') != 'message' or item.get('phase') != 'commentary']}
    text = providers.response_text(body, common.SubmissionError, protocol=protocol)
    (output / 'submission_input.txt').write_text(common.redact(text), encoding='utf-8')
    try:
        fenced = re.fullmatch(r"\s*```(?:json)?[ \t]*\r?\n(.*?)\r?\n```\s*", text, flags=re.DOTALL | re.IGNORECASE)
        if fenced:
            text = fenced.group(1)
        return common.strict_json(text)
    except ValueError as exc:
        raise common.SubmissionError('Generated text is not a single valid JSON object') from exc
