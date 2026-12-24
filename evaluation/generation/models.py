"""Configuration-driven LiteLLM model factory for the Agent loop, using the shared API client."""
from __future__ import annotations

import copy
import time
from .. import common, config as configuration, usage as accounting
from ..common import BudgetExceeded, ServiceFailure
from . import conversation, client
from .client import serializable


def create_model(ws, provider, model_name, max_steps):
    """Build the same logged, bounded model using only the selected configuration."""
    if not isinstance(model_name, str) or not model_name.strip() or model_name != model_name.strip():
        raise common.SetupError('A nonempty model name without surrounding whitespace is required')
    settings = configuration.resolve_model_config(ws.config, provider, model_name)
    route = client.connection(settings, model_name, ws.limits['model_timeout_seconds'])
    from smolagents import LiteLLMModel

    class LoggedModel(LiteLLMModel):
        def __init__(self):
            super().__init__(model_id=route['model'], api_base=route['api_base'], api_key=route['api_key'],
                retry=False, num_retries=0, timeout=route['timeout'], **settings['model_params'])
            self.calls = self.total_input = self.total_output = 0
            self.total_reasoning = 0
            self.reasoning_usage_reported = False

        def invoke(self, messages, tools, prefix):
            from smolagents.models import get_tool_json_schema

            schemas = [get_tool_json_schema(tool) for tool in tools]
            effective = {**settings, 'model_params': copy.deepcopy(self.kwargs)}
            effective['model_params']['max_retries'] = 0
            payload = client.request(effective, route, conversation.responses_input(messages),
                tools=[{'type': 'function', **schema['function'], 'strict': False} for schema in schemas])
            payload['include'] = ['reasoning.encrypted_content']
            if self.calls == max_steps:
                payload['tool_choice'] = 'required'
            record = {'model': model_name, 'provider': provider, 'api_mode': settings['api_mode'],
                      'litellm_model': self.model_id, 'api_base': settings['api_base'],
                      'model_params': settings['model_params'], 'messages': serializable(messages),
                      'tools': [tool.name for tool in tools], 'provider_native_search': False,
                      'protocol_request': {k: v for k, v in payload.items() if k != 'api_key'}}
            common.save_json(ws.root / (prefix + '_request.json'), record)
            with accounting.request('generation', settings.get('provider', provider), model_name) as call:
                response = client.invoke(payload, library=self.client)
                call['body'] = response
            return conversation.responses_message(response)

        def generate(self, messages, **kwargs):
            if self.calls >= max_steps or not kwargs.get('tools_to_call_from'):
                raise BudgetExceeded('Step budget exhausted; extra fallback model calls are forbidden')
            ws.remaining()
            self.calls += 1
            remaining = max_steps - self.calls + 1
            tools = kwargs['tools_to_call_from']
            if remaining <= 15:
                tools = [tool for tool in tools if tool.name not in {'search', 'fetch'}]
            if remaining == 1:
                tools = [tool for tool in tools if tool.name == 'final_answer']
                notice = ('Final step. Call final_answer exactly once now. Use existing valid file paths '
                          'or submit data_table, chart_code and sources inline. Submit partial coverage '
                          'using only collected rows. Never invent missing observations or URLs.')
            elif remaining <= 15:
                notice = (f'{remaining} steps left including this one. The last step is reserved for submission. '
                          'Save collected rows to /work/data_table.json, runnable Altair code to '
                          '/work/chart_code.py and URLs to /work/sources.json. Partial coverage is allowed. '
                          'Use null for unknown values and keep all requested fields. '
                          + 'Stop collecting now and finish the files.')
            elif self.calls % 20 == 0:
                notice = ('Save a checkpoint now: write the collected and normalized rows to '
                          '/work/data_table.json, actual source URLs to /work/sources.json, '
                          'and preserve intermediate files needed to complete the chart. '
                          'Keep previously collected valid rows. Use null for unknown fields. '
                          'After saving, continue collecting within the remaining budget.')
            else:
                notice = None
            if remaining <= 15:
                diagnostics = ws.delivery_check()
                notice += '\nCurrent delivery files: ' + str(diagnostics)
                if remaining > 1:
                    notice += ' Use run_python to create or repair the files, then render_chart to verify them. Do not submit paths that do not exist.'
            if notice:
                from smolagents.models import ChatMessage, MessageRole
                messages = [*messages, ChatMessage(role=MessageRole.USER, content=notice)]
                ws.event('step_notice', remaining=remaining)
            prefix = f'model_{self.calls:04d}'
            kwargs.pop('stop_sequences', None)
            attempts = []
            max_retries = ws.limits['model_max_retries']
            for attempt in range(max_retries + 1):
                try:
                    # smolagents gives constructor kwargs priority; refresh this
                    # field so retries also respect the remaining run budget.
                    self.kwargs['timeout'] = ws.remaining(ws.limits['model_timeout_seconds'])
                    message = self.invoke(messages, tools, prefix)
                    attempts.append({'attempt': attempt + 1, 'ok': True})
                    common.save_json(ws.root / (prefix + '_response.json'), serializable(message))
                    usage = message.token_usage
                    self.total_input += usage.input_tokens if usage else 0
                    self.total_output += usage.output_tokens if usage else 0
                    body = conversation.plain(message.raw)
                    raw_usage = body.get('usage', {}) if isinstance(body, dict) else {}
                    details = raw_usage.get('output_tokens_details') or raw_usage.get('completion_tokens_details') or {}
                    if isinstance(details.get('reasoning_tokens'), int):
                        self.reasoning_usage_reported = True
                        self.total_reasoning += details['reasoning_tokens']
                    common.save_json(ws.root / 'usage.json', {'decision_calls': self.calls,
                        'input_tokens': self.total_input, 'output_tokens': self.total_output,
                        'reasoning_tokens': self.total_reasoning if self.reasoning_usage_reported else None,
                        'api_mode': settings['api_mode'],
                        'actual_model': message.raw.get('model') if isinstance(message.raw, dict) else getattr(message.raw, 'model', None)})
                    ws.event('model_response', call=self.calls, attempts=attempts, usage=serializable(usage))
                    return message
                except Exception as exc:
                    status = getattr(exc, 'status_code', None)
                    attempts.append({'attempt': attempt + 1, 'status': status, 'error': str(exc)})
                    common.save_json(ws.root / (prefix + '_errors.json'), attempts)
                    if common.is_billing_error(exc):
                        # BaseException escapes smolagents' ordinary repair loop.
                        raise ServiceFailure('Model billing/quota exhausted: ' + str(exc)) from exc
                    transient = status == 429 or (isinstance(status, int) and status >= 500) or any(
                        s in type(exc).__name__.lower() for s in ['connection', 'timeout'])
                    if not transient or attempt == max_retries:
                        raise ServiceFailure('Model API failed: ' + str(exc)) from exc
                    time.sleep(min(2 ** attempt, ws.remaining()))
            raise AssertionError('unreachable')

    return LoggedModel()
