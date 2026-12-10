"""Preserve provider reasoning and real tool messages through smolagents memory."""
from __future__ import annotations

import copy
import json


def plain(value):
    if hasattr(value, 'model_dump'):
        return value.model_dump(exclude_none=True)
    return copy.deepcopy(value)


def text(content):
    if isinstance(content, str):
        return content
    return '\n'.join(part.get('text', '') for part in content or [] if part.get('type') == 'text')


def message_payload(message):
    """Bypass smolagents' cleaner, which drops reasoning and real tool fields."""
    if isinstance(message, dict):
        return copy.deepcopy(message)
    if hasattr(message, '_wire_message'):
        return copy.deepcopy(message._wire_message)
    role = str(getattr(message.role, 'value', message.role))
    role = {'tool-call': 'assistant', 'tool-response': 'user'}.get(role, role)
    return {'role': role, 'content': text(message.content)}


def remember_chat_response(message, response):
    raw = plain(response.choices[0].message)
    fields = {'role', 'content', 'tool_calls', 'reasoning_content', 'thinking_blocks',
              'provider_specific_fields', 'refusal'}
    message._wire_message = {key: copy.deepcopy(value) for key, value in raw.items()
                             if key in fields and value is not None}
    message._wire_message.setdefault('content', None)
    return message


def step_messages(step):
    from smolagents.models import ChatMessage, MessageRole

    original = step.model_output_message
    if original is None:
        return step.to_messages()
    messages = [original]
    results = getattr(step, '_tool_results', {})
    for call in original.tool_calls or []:
        output = results.get(call.id)
        if output is None:
            output = str(step.error) if step.error else (step.observations or 'Tool returned no output.')
        response = ChatMessage(role=MessageRole.TOOL_RESPONSE, content=output)
        response._wire_message = {'role': 'tool', 'tool_call_id': call.id,
                                  'name': call.function.name, 'content': output}
        messages.append(response)
    if step.error:
        messages.append(ChatMessage(role=MessageRole.USER,
            content='Error: ' + str(step.error) + '\nCorrect the error and continue with the available tools.'))
    return messages


def responses_input(messages):
    """Replay complete Responses output items, including encrypted reasoning."""
    result = []
    for message in messages:
        if hasattr(message, '_response_output'):
            result.extend(copy.deepcopy(message._response_output))
            continue
        item = message_payload(message)
        if item['role'] == 'tool':
            result.append({'type': 'function_call_output', 'call_id': item['tool_call_id'],
                           'output': item['content']})
        elif item.get('tool_calls'):
            if item.get('content'):
                result.append({'role': 'assistant', 'content': text(item['content'])})
            for call in item['tool_calls']:
                args = call['function']['arguments']
                result.append({'type': 'function_call', 'call_id': call['id'],
                               'name': call['function']['name'],
                               'arguments': args if isinstance(args, str) else json.dumps(args)})
        else:
            result.append({'role': item['role'], 'content': text(item.get('content'))})
    return result


def responses_message(response):
    from smolagents.models import ChatMessage, MessageRole, TokenUsage

    body = plain(response)
    if body.get('status') != 'completed' or body.get('error') or body.get('incomplete_details'):
        raise ValueError('Agent model response did not complete: ' + str(body.get('status')))
    calls, chunks = [], []
    for item in body.get('output', []):
        if item['type'] == 'function_call':
            calls.append({'id': item['call_id'], 'type': 'function', 'function': {
                'name': item['name'], 'arguments': item['arguments']}})
        elif item['type'] == 'message':
            chunks.extend(p.get('text', '') for p in item.get('content', []) if p['type'] == 'output_text')
        elif item['type'] not in {'reasoning'}:
            raise ValueError('Unexpected Agent response item: ' + item['type'])
    usage = body.get('usage') or {}
    message = ChatMessage(role=MessageRole.ASSISTANT, content=''.join(chunks), tool_calls=calls or None,
                         raw=response, token_usage=TokenUsage(input_tokens=usage.get('input_tokens', 0),
                                                              output_tokens=usage.get('output_tokens', 0)))
    message._response_output = copy.deepcopy(body.get('output', []))
    return message
