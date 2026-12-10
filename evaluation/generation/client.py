"""One LiteLLM Responses entry point for all generation providers and modes."""
from __future__ import annotations
from dataclasses import asdict, is_dataclass
import copy
import json
import os
import warnings

warnings.filterwarnings('ignore', message='Pydantic serializer warnings', category=UserWarning)
import time
from .. import common, config as configuration


def serializable(value):
    def convert(item):
        if is_dataclass(item):
            return asdict(item)
        if hasattr(item, 'model_dump'):
            result = item.model_dump(exclude_none=True)
            original = getattr(item, '_widevis_raw_responses', None)
            if original:
                result['provider_responses'] = copy.deepcopy(original)
            return result
        return str(item)
    body = json.loads(json.dumps(value, default=convert, ensure_ascii=False))
    # SDK-normalized responses can keep search metadata outside model_dump().
    hidden = getattr(value, '_hidden_params', {}) or {}
    if isinstance(body, dict):
        visible = {key: copy.deepcopy(hidden[key]) for key in [
            'provider_specific_fields', 'vertex_ai_grounding_metadata', 'grounding_metadata',
            'search_info', 'web_search', 'search_results'] if hidden.get(key)}
        if visible:
            body['sdk_metadata'] = visible
    return json.loads(json.dumps(body, default=convert, ensure_ascii=False))


def prepare_sdk():
    os.environ.setdefault('LITELLM_LOCAL_MODEL_COST_MAP', 'True')
    # Pin the transport to avoid hidden compatible-provider SDK retries.
    os.environ['EXPERIMENTAL_OPENAI_BASE_LLM_HTTP_HANDLER'] = 'true'


def connection(settings, model, timeout):
    key = os.environ.get(settings['api_key_env'])
    if not key:
        raise common.SetupError(settings['api_key_env'] + ' is unset; configure it locally')
    common.SECRET_ENV_NAMES.add(settings['api_key_env'])
    prepare_sdk()
    return {'model': settings['prefix'] + '/' + model, 'api_base': settings['api_base'],
            'api_key': key, 'num_retries': 0, 'max_retries': 0, 'timeout': timeout}


def request(settings, route, items, *, tools=None, extra_params=None):
    """The framework supplies one input/tool schema; LiteLLM translates providers."""
    params = configuration.merge_model_params(settings['model_params'], extra_params or {})
    effort = params.pop('reasoning_effort', None)
    if effort is not None:
        params['reasoning'] = configuration.merge_model_params(params.get('reasoning', {}), {'effort': effort})
    if tools is None and 'tools' not in params:
        params.pop('tool_choice', None)
    payload = {**route, **params, 'input': items, 'store': False}
    if tools is not None:
        payload['tools'] = tools
    return payload


def _collect_stream(stream, *, timeout=None):
    deadline = (time.monotonic() + timeout) if timeout else None
    final = None
    for event in stream:
        if deadline is not None and time.monotonic() > deadline:
            if hasattr(stream, 'close'):
                try:
                    stream.close()
                except Exception:
                    pass
            raise common.APIError(f'Responses stream exceeded wall-clock timeout ({timeout}s)')
        kind = getattr(event, 'type', None)
        if kind is None and isinstance(event, dict):
            kind = event.get('type')
        name = getattr(kind, 'value', kind)
        if name in {'response.completed', 'response.incomplete', 'response.failed'}:
            final = getattr(event, 'response', None)
            if final is None and isinstance(event, dict):
                final = event.get('response')
    if final is None:
        raise common.APIError('Responses stream ended without a completed response')
    return final


def invoke(payload, *, library=None):
    prepare_sdk()
    if library is None:
        import litellm as library
    captured = []
    def log_api(details):
        raw = details.get('original_response')
        if isinstance(raw, str):
            try:
                raw = common.strict_json(raw)
            except ValueError:
                return
        elif hasattr(raw, 'model_dump'):
            raw = raw.model_dump(exclude_none=True)
        if isinstance(raw, dict) and raw not in captured:
            captured.append(copy.deepcopy(raw))
    response = library.responses(**payload, logger_fn=log_api)
    if payload.get('stream') and not isinstance(response, dict) and not hasattr(response, 'model_dump') and hasattr(response, '__iter__'):
        response = _collect_stream(response, timeout=payload.get('timeout'))
    if captured:
        # Request-local capture only; no global callback or credentials are saved.
        setattr(response, '_widevis_raw_responses', captured)
    return response
