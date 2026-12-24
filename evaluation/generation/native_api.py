"""Provider HTTP transport, response parsing and model selection."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from .. import common, config as configuration, usage as accounting


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api_post(provider, payload, output, stage, *, model=None, config=None, settings=None):
    model = model or payload.get('model')
    if not isinstance(model, str) or not model.strip():
        raise common.SetupError('A nonempty model ID is required')
    settings = settings if settings is not None else configuration.resolve_model_config(
        config if config is not None else configuration.load_config(), provider, model)
    protocol = 'responses'
    variable = settings['api_key_env']
    common.SECRET_ENV_NAMES.add(variable)
    url = settings['api_base'].rstrip('/') + '/responses'
    key = os.environ.get(variable)
    if not key:
        raise common.SetupError(f'{variable} is unset. Export it in this terminal or use the project .env.')
    started = time.monotonic()
    attempts = []
    for attempt in range(3):
        auth = {'Authorization': 'Bearer ' + key}
        req = urllib.request.Request(url, data=json.dumps(payload, allow_nan=False).encode('utf-8'),
                                     headers={**auth, 'Content-Type': 'application/json'})
        try:
            with accounting.request('L2' if stage == 'l2_judge' else 'L3', provider, model) as call:
                with urllib.request.build_opener(NoRedirect).open(req, timeout=common.API_TIMEOUT) as response:
                    raw = response.read().decode('utf-8')
                (output / f'{stage}_raw_response.json').write_text(common.redact(raw), encoding='utf-8')
                try:
                    body = common.strict_json(raw)
                except ValueError as exc:
                    raise common.APIError('Provider returned an invalid JSON response envelope') from exc
                if not isinstance(body, dict):
                    raise common.APIError('Provider response envelope must be a JSON object')
                call['body'] = body
            attempts.append({'attempt': attempt + 1, 'http': 200})
            status = body.get('status')
            common.save_json(output / f'{stage}_api.json', {'provider': provider, 'requested_model': model, 'request_url': url, 'protocol': protocol,
                'actual_model': body.get('model'),
                'response_id': body.get('id'),
                'status': status,
                'usage': body.get('usage'),
                'elapsed_seconds': round(time.monotonic() - started, 2), 'attempts': attempts})
            if body.get('error') and common.is_billing_error(body['error']):
                raise common.BillingError(f'{provider} billing/quota exhausted: ' + str(body['error']))
            if body.get('status') == 'failed':
                raise common.APIError('Provider returned a failed response: ' + str(body.get('error')))
            if body.get('error'):
                raise common.APIError(f'{provider} returned an API error: ' + str(body['error']))
            return body
        except urllib.error.HTTPError as exc:
            detail = common.redact(exc.read().decode('utf-8', errors='replace'))[:4000]
            attempts.append({'attempt': attempt + 1, 'http': exc.code, 'error': detail})
            retry = exc.code == 429 or 500 <= exc.code <= 599
            message = f'{provider} HTTP {exc.code}: {detail}'
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            attempts.append({'attempt': attempt + 1, 'error': common.redact(str(exc))})
            retry, message = True, f'{provider} connection error: {common.redact(str(exc))}'
        common.save_json(output / f'{stage}_api.json', {'provider': provider, 'requested_model': model, 'request_url': url, 'protocol': protocol,
                  'elapsed_seconds': round(time.monotonic() - started, 2), 'attempts': attempts})
        if common.is_billing_error(message):
            raise common.BillingError(message)
        if not retry or attempt == 2:
            raise common.APIError(message)
        time.sleep(2 ** (attempt + 1))
    raise AssertionError('Unreachable')


def _response_protocol(provider, protocol):
    if protocol is not None:
        return protocol
    aliases = {'deepseek': 'responses', 'openai': 'responses', 'kimi': 'responses',
               'claude': 'messages', 'qwen': 'chat_completions', 'glm': 'chat_completions', 'gemini': 'gemini'}
    return aliases.get(provider, provider)


def response_text(body, error_type, provider='deepseek', *, protocol=None):
    provider = protocol if protocol is not None else provider
    protocol = _response_protocol(provider, protocol)
    if body.get('error') and common.is_billing_error(body['error']):
        raise common.BillingError(f'{provider} billing/quota exhausted: ' + str(body['error']))
    if body.get('status') == 'failed':
        raise common.APIError('Provider returned a failed response: ' + str(body.get('error')))
    if body.get('error'):
        raise common.APIError(f'{provider} returned an API error: ' + str(body['error']))
    if protocol == 'messages':
        if body.get('stop_reason') in {'pause_turn', 'tool_use'}:
            raise common.APIError('Claude requires another API turn (' + body['stop_reason'] +
                                  '); this single-response runner does not continue tool turns')
        if body.get('stop_reason') != 'end_turn':
            raise error_type('Claude response did not complete: ' + str(body.get('stop_reason')))
        blocks = body.get('content') or []
        last_tool = -1
        for index, block in enumerate(blocks):
            if block.get('type') in {'server_tool_use', 'web_search_tool_result'}:
                last_tool = index
            if block.get('type') == 'web_search_tool_result' and isinstance(block.get('content'), dict):
                if block['content'].get('type') == 'web_search_tool_result_error':
                    raise common.APIError('Claude search failed: ' + str(block['content'].get('error_code')))
        # Text before server tool results belongs to intermediate search turns.
        text = ''.join(block.get('text', '') for block in blocks[last_tool + 1:] if block.get('type') == 'text')
        if not text.strip():
            raise error_type('Claude returned no final text')
        return text
    if protocol == 'chat_completions':
        choices = body.get('choices') or []
        if len(choices) != 1:
            raise error_type(f'{provider} must return exactly one final choice')
        choice = choices[0]
        message = choice.get('message') or {}
        if choice.get('finish_reason') == 'tool_calls' or message.get('tool_calls'):
            raise common.APIError(f'{provider} returned an unresolved tool call; no client tool loop is implemented')
        if choice.get('finish_reason') != 'stop':
            raise error_type(f'{provider} response did not complete: ' + str(choice.get('finish_reason')))
        text = message.get('content')
        if message.get('refusal') or not isinstance(text, str) or not text.strip():
            raise error_type(f'{provider} returned no final text or refused the request')
        return text
    if protocol == 'gemini':
        candidates = body.get('candidates') or []
        if not candidates:
            raise error_type('Gemini returned no candidate: ' + str(body.get('promptFeedback')))
        candidate = candidates[0]
        if candidate.get('finishReason') != 'STOP':
            raise error_type('Gemini response did not complete: ' + str(candidate.get('finishReason')))
        text = ''.join(part.get('text', '') for part in candidate.get('content', {}).get('parts', []) if not part.get('thought'))
        if not text.strip():
            raise error_type('Gemini returned no final text')
        return text
    if body.get('status') != 'completed' or body.get('error') or body.get('incomplete_details'):
        raise error_type('Response did not complete: ' + str(body.get('status')) + '; ' + str(body.get('incomplete_details') or body.get('error')))
    text = ''.join(part.get('text', '') for item in body.get('output', [])
                   if item.get('type') == 'message' and item.get('role') == 'assistant'
                   for part in item.get('content', []) if part.get('type') == 'output_text')
    if not text.strip():
        raise error_type('Response has no assistant output text')
    return text


def search_records(body, provider='deepseek', *, protocol=None):
    protocol = _response_protocol(provider, protocol)
    if protocol == 'messages':
        return [block for block in body.get('content', [])
                if block.get('type') == 'web_search_tool_result' or
                (block.get('type') in {'server_tool_use', 'tool_use'} and block.get('name') == 'web_search')]
    if protocol == 'chat_completions':
        records = []
        # Preserve returned provider metadata; missing metadata is not evidence
        # that no search happened, and a source list is not a browsing trace.
        for field in ['web_search', 'search_info', 'search_results', 'grounding_metadata', 'groundingMetadata', 'vertex_ai_grounding_metadata']:
            if body.get(field):
                records.append({field: body[field]})
        for index, choice in enumerate(body.get('choices', [])):
            message = choice.get('message') or {}
            for field in ['web_search', 'search_info', 'search_results', 'grounding_metadata', 'groundingMetadata', 'vertex_ai_grounding_metadata']:
                if message.get(field):
                    records.append({'choice_index': index, field: message[field]})
            metadata = message.get('provider_specific_fields') or {}
            for field in ['grounding_metadata', 'groundingMetadata', 'vertex_ai_grounding_metadata', 'search_info', 'web_search']:
                if metadata.get(field):
                    records.append({'choice_index': index, field: metadata[field]})
            for call in message.get('tool_calls') or []:
                if call.get('type') == 'web_search' or call.get('function', {}).get('name') in {'web_search', '$web_search'}:
                    records.append({'choice_index': index, 'tool_call': call})
        hidden = body.get('provider_specific_fields') or {}
        for field in ['grounding_metadata', 'groundingMetadata', 'vertex_ai_grounding_metadata', 'search_info', 'web_search']:
            if hidden.get(field):
                records.append({field: hidden[field]})
        return records
    if protocol == 'gemini':
        return [{'candidate_index': i, 'grounding_metadata': candidate['groundingMetadata']}
                for i, candidate in enumerate(body.get('candidates', [])) if candidate.get('groundingMetadata')]
    records = [item for item in body.get('output', []) if item.get('type') == 'web_search_call']
    fields = ['web_search', 'search_info', 'search_results', 'grounding_metadata', 'groundingMetadata', 'vertex_ai_grounding_metadata']
    for container in [body, body.get('provider_specific_fields') or {}, body.get('sdk_metadata') or {}]:
        for field in fields:
            if container.get(field):
                records.append({field: container[field]})
    for original in body.get('provider_responses') or []:
        if original.get('candidates') is not None:
            original_protocol = 'gemini'
        elif original.get('choices') is not None:
            original_protocol = 'chat_completions'
        elif original.get('content') is not None and 'stop_reason' in original:
            original_protocol = 'messages'
        else:
            original_protocol = 'responses'
        for record in search_records(original, protocol=original_protocol):
            if record not in records:
                records.append(record)
    return records


