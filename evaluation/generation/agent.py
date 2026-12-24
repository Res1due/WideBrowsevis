"""Public-only smolagents generation, supervised by a separate parent process."""
from __future__ import annotations
import importlib.metadata
import importlib.util
import json
import multiprocessing
import os
import shutil
from pathlib import Path
import time
import traceback
import uuid
from .. import common, config as configuration, usage as accounting
from ..config import resolve_model_config, resolve_limits
from ..execution import rendering
from ..execution.sandbox import cleanup_containers
from ..tools.workspace import AgentWorkspace
from ..tools.registry import smol_tools, final_answer_tool
from ..common import BudgetExceeded
from .models import create_model
from .native import public_prompts
from .conversation import step_messages


def preflight(config, *, provider='openai', model=None, max_steps=None, timeout=None):
    model_config = resolve_model_config(config, provider, model)
    limits = resolve_limits(config, max_steps=max_steps, timeout=timeout)
    settings = configuration.validate_agent_settings(config)
    for name in [model_config['api_key_env'], settings['search_api_key_env']]:
        if not os.getenv(name):
            raise common.SetupError(name + ' is unset; configure it locally, never paste it into the chat')
    if importlib.util.find_spec('smolagents') is None or importlib.util.find_spec('litellm') is None:
        raise common.SetupError('Install Agent dependencies: python -m pip install -r evaluation/requirements.txt')
    for package, expected in [('smolagents', '1.26.0'), ('litellm', '1.106.6')]:
        if importlib.metadata.version(package) != expected:
            raise common.SetupError(f'Agent requires {package}=={expected}; install evaluation/requirements.txt')
    if not (common.ROOT / 'prompts/agent.md').is_file():
        raise common.SetupError('Missing prompts/agent.md')
    configuration.load_prompts()
    return {'framework': 'smolagents', 'max_steps': limits['max_steps'],
            'timeout_seconds': limits['timeout_seconds'], 'limits': limits,
            'search_provider': 'deepseek', 'search_url': settings['search_url'],
            'search_api_key_env': settings['search_api_key_env'], 'provider_native_search': False,
            'generation_provider': provider, 'model_config': model_config,
            'worker_image_id': rendering.check_docker(settings['worker_image'])}


def make_agent(ws, description, model_name, max_steps, *, provider='openai'):
    from smolagents import ToolCallingAgent
    from smolagents.agents import ActionOutput, ToolOutput
    from smolagents.memory import ActionStep, TaskStep
    from smolagents.models import ChatMessage, MessageRole

    class BoundedAgent(ToolCallingAgent):
        def _step_stream(self, memory_step):
            if self.step_number == max_steps:
                paths = {'table_path': 'work/data_table.json', 'code_path': 'work/chart_code.py',
                         'sources_path': 'work/sources.json'}
                try:
                    submission = ws.prepare_submission(paths)
                except (common.SubmissionError, ValueError, OSError) as exc:
                    # Keep this last decision available for inline or alternate-path delivery.
                    ws.event('final_files_unavailable', error=str(exc))
                else:
                    ws.event('forced_submission', rows=len(submission['data_table']))
                    # The normal final_answer_checks still validate and render the frozen table.
                    yield ActionOutput(output=submission, is_final_answer=True)
                    return
            yield from super()._step_stream(memory_step)

        def process_tool_calls(self, chat_message, memory_step):
            if self.step_number >= max_steps - 14:
                calls = chat_message.tool_calls or []
                if any(call.function.name in {'search', 'fetch'} for call in calls):
                    from smolagents.utils import AgentToolExecutionError
                    raise AgentToolExecutionError('Collection is closed. Finish the existing delivery files.', self.logger)
            if self.step_number == max_steps:
                calls = chat_message.tool_calls or []
                if len(calls) != 1 or calls[0].function.name != 'final_answer':
                    raise BudgetExceeded('Last step requires exactly one final_answer')
            memory_step._tool_results = {}
            for output in super().process_tool_calls(chat_message, memory_step):
                if isinstance(output, ToolOutput):
                    memory_step._tool_results[output.id] = output.observation
                yield output

        def write_memory_to_messages(self, summary_mode=False):
            messages = self.memory.system_prompt.to_messages(summary_mode=summary_mode)
            tasks = [s for s in self.memory.steps if isinstance(s, TaskStep)]
            if tasks:
                messages.extend(tasks[0].to_messages(summary_mode=summary_mode))
            messages.append(ChatMessage(role=MessageRole.USER, content=[{'type': 'text',
                'text': 'Workspace summary (self-reported, not verified): ' + json.dumps(ws.summary(), ensure_ascii=False)}]))
            for step in [s for s in self.memory.steps if isinstance(s, ActionStep)][-ws.limits['history_steps']:]:
                messages.extend(step_messages(step))
            return messages

    ws.public_attributes = tuple(description['attributes'])
    system, task = public_prompts(description['query'], description['attributes'], description['id'])
    adapter = (common.ROOT / 'prompts/agent.md').read_text()
    if not adapter.strip():
        raise common.SetupError('Empty prompts/agent.md')
    prompt = system.rstrip() + '\n\n' + adapter
    common.save_json(ws.root / 'public_input.json', description)
    (ws.root / 'instructions.md').write_text(prompt)
    (ws.root / 'task.txt').write_text(task)
    engine = BoundedAgent(model=create_model(ws, provider, model_name, max_steps),
                         tools=smol_tools(ws) + [final_answer_tool(ws)], instructions=prompt,
                         max_steps=max_steps, max_tool_threads=1, add_base_tools=False,
                         planning_interval=None, final_answer_checks=[ws.validate_final], return_full_result=True)
    return engine, task


def _batch_agent(journal, **kwargs):
    with accounting.track(journal):
        run_agent(**kwargs)


def run_agent(description, *, provider, model, output, config, max_steps, timeout, token):
    ws = AgentWorkspace(output, config, deadline=time.monotonic() + timeout, token=token)
    try:
        engine, task = make_agent(ws, description, model, max_steps, provider=provider)
        print(f'Agent started: {provider}/{model}, DeepSeek Search API, {max_steps} steps / {timeout}s', flush=True)
        result = engine.run(task)
        if result.state != 'success' or ws.accepted is None:
            raise BudgetExceeded('Agent ended without validated artifacts')
        common.save_json(ws.root / 'final_submission.json', ws.accepted)
        state = {'status': 'complete', 'rows': len(ws.accepted['data_table']), 'framework_state': result.state}
    except BudgetExceeded as exc:
        state = {'status': 'completion_failed', 'stop_reason': 'budget_exhausted', 'error': str(exc)}
    except BaseException as exc:
        state = {'status': 'evaluation_incomplete', 'error': str(exc), 'error_type': type(exc).__name__}
        if common.is_billing_error(exc):
            state.update(stop_reason='billing_exhausted', retryable=False)
        (ws.root / 'error_traceback.txt').write_text(common.redact(traceback.format_exc()))
    finally:
        cleanup_containers(token)
        shutil.rmtree(ws.tmp, ignore_errors=True)
    common.save_json(ws.root / 'status.json', state)


def generate_submission(description, *, provider, model, output, config=None, max_steps=None, timeout=None):
    config = config or configuration.load_config()
    limits = resolve_limits(config, max_steps=max_steps, timeout=timeout)
    max_steps, timeout = limits['max_steps'], limits['timeout_seconds']
    metadata = preflight(config, provider=provider, model=model, max_steps=max_steps, timeout=timeout)
    public = {k: description[k] for k in ['id', 'query', 'language', 'attributes']}
    folder = Path(output).resolve() / 'agent'
    folder.mkdir(parents=True, exist_ok=True)
    common.save_json(folder / 'settings.json', metadata)
    token = uuid.uuid4().hex
    process = multiprocessing.get_context('spawn').Process(target=_batch_agent, kwargs={
        'journal': accounting.journal,
        'description': public, 'provider': provider, 'model': model, 'output': str(Path(output).resolve()),
        'config': config, 'max_steps': max_steps, 'timeout': timeout, 'token': token})
    process.start()
    try:
        process.join(timeout)
        if process.is_alive():
            process.terminate()
            process.join(5)
            if process.is_alive():
                process.kill()
                process.join(5)
            common.save_json(folder / 'status.json', {'status': 'completion_failed', 'stop_reason': 'wall_clock_timeout'})
    finally:
        if process.is_alive():
            process.kill()
            process.join(5)
        cleanup_containers(token)
        shutil.rmtree(folder / 'tmp', ignore_errors=True)
    path = folder / 'status.json'
    state = common.strict_json(path.read_text()) if path.is_file() else {'status': 'evaluation_incomplete', 'error': 'Agent exited without status'}
    if state['status'] == 'completion_failed':
        raise common.SubmissionError(state.get('error', state.get('stop_reason', 'Agent failed')))
    if state.get('stop_reason') == 'billing_exhausted':
        raise common.BillingError(state.get('error', 'API credits or account quota exhausted'))
    if state['status'] != 'complete':
        raise common.APIError(state.get('error', 'Agent evaluation incomplete'))
    submission = common.strict_json((folder / 'final_submission.json').read_text())
    common.save_json(Path(output) / 'generation_request.json', {'provider': provider, 'model': model,
        'mode': 'agent', 'public_input': public, 'search_provider': 'deepseek',
        'search_url': config['agent']['search_url'], 'provider_native_search': False})
    (Path(output) / 'submission_input.txt').write_text(common.redact(json.dumps(submission, ensure_ascii=False)))
    return submission
