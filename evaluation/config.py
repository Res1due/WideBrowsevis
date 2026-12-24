"""Load configuration, merge model overrides and validate runtime settings."""
from __future__ import annotations
import copy
import math
from pathlib import Path
import re
from urllib.parse import urlsplit
from . import common


def load_environment():
    if (common.ROOT / '.env').is_file():
        try:
            from dotenv import load_dotenv
        except ImportError as exc:
            raise common.SetupError('Install host dependencies: python -m pip install -r evaluation/requirements.txt') from exc
        load_dotenv(common.ROOT / '.env', override=False)


def load_prompts():
    prompts = {}
    for key, filename in [('system_prompt', 'system.md'), ('user_template', 'user.md'), ('l3_prompt', 'judge.md')]:
        path = common.ROOT / 'prompts' / filename
        try:
            prompts[key] = path.read_text(encoding='utf-8')
        except OSError as exc:
            raise common.SetupError(f'Cannot load prompt template {path}: {exc}') from exc
        if not prompts[key].strip():
            raise common.SetupError(f'Prompt template is empty: {path}')
    return prompts


def load_config():
    config = common.strict_json((common.ROOT / 'bv_config.json').read_text(encoding='utf-8'))
    required = {'docker_image', 'judge_model', 'providers'}
    optional = {'language', 'cases_root', 'reference_root', 'agent', 'generation_defaults', 'provider_overrides', 'model_overrides', 'search', 'l2'}
    if not isinstance(config, dict) or not required <= set(config) or set(config) - required - optional:
        raise common.SetupError('bv_config.json requires docker_image, judge_model and top-level providers; agent is optional')
    for key, default in (('cases_root', 'datasets'), ('reference_root', 'reference')):
        value = config.get(key, default)
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise common.SetupError(f'{key} must be a nonempty directory path without surrounding whitespace')
    language = config.get('language', 'en')
    if not isinstance(language, str) or language not in {'zh', 'en'}:
        raise common.SetupError('language must be "zh" or "en"')
    if not all(isinstance(config[k], str) and config[k].strip() for k in ['docker_image', 'judge_model']):
        raise common.SetupError('docker_image and judge_model must be nonempty strings')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/:@-]*', config['docker_image']):
        raise common.SetupError('docker_image must be a valid Docker image reference')
    if config['judge_model'] != common.JUDGE_MODEL:
        raise common.SetupError('The evaluation model is fixed to ' + common.JUDGE_MODEL)
    if not isinstance(config['providers'], dict) or not config['providers']:
        raise common.SetupError('Configure top-level providers in bv_config.json')
    l2 = config.get('l2', {})
    if not isinstance(l2,dict) or set(l2) - {'max_states','table_chars','probe_chars','perturbation_chars','input_tokens'}:
        raise common.SetupError('Unknown l2 setting')
    for key, value in l2.items():
        if type(value) is not int or value < (1 if key == 'max_states' else 1000):
            raise common.SetupError('Invalid l2 budget: ' + key)
    validate_generation_config(config)
    for provider in config['providers']:
        resolve_model_config(config, provider)
    return config


def _resolve_root_dir(value, name):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise common.SetupError(f'{name} must be a nonempty directory path')
    root = Path(value).expanduser()
    root = (root if root.is_absolute() else common.ROOT / root).resolve()
    if not root.is_dir():
        raise common.SetupError(f'{name} is not a directory: {root}')
    return root


def resolve_route(config):
    """Compose active (cases_file, reference_dir) from language, cases_root and reference_root."""
    cases_root = _resolve_root_dir(config.get('cases_root', 'datasets'), 'cases_root')
    reference_base = _resolve_root_dir(config.get('reference_root', 'reference'), 'reference_root')
    language = config.get('language', 'en')
    if not isinstance(language, str) or language not in {'zh', 'en'}:
        raise common.SetupError('language must be "zh" or "en"')
    cases_file = (cases_root / f'cases_{language}.json').resolve()
    if not cases_file.is_file():
        raise common.SetupError('Missing cases file: ' + str(cases_file))
    reference_dir = (reference_base / language).resolve()
    if not reference_dir.is_dir():
        raise common.SetupError('reference_root is not a directory: ' + str(reference_dir))
    return cases_file, reference_dir


def resolve_limits(config, *, max_steps=None, timeout=None):
    settings = config.get('agent')
    raw = settings.get('limits') if isinstance(settings, dict) else None
    positive_ints = {'max_steps', 'history_steps'}
    retries = {'model_max_retries', 'search_max_retries', 'run_max_retries'}
    seconds = {'timeout_seconds', 'model_timeout_seconds', 'tool_timeout_seconds', 'http_timeout_seconds'}
    if not isinstance(raw, dict) or set(raw) != positive_ints | retries | seconds:
        raise common.SetupError('Configure all nine agent.limits fields; see evaluation/docs/MODEL_CONFIG.md')
    limits = dict(raw)
    if max_steps is not None:
        limits['max_steps'] = max_steps
    if timeout is not None:
        limits['timeout_seconds'] = timeout
    for name in positive_ints | retries:
        minimum = 0 if name in retries else 1
        if type(limits[name]) is not int or limits[name] < minimum:
            raise common.SetupError('agent.limits.' + name + f' must be an integer >= {minimum}')
    for name in seconds:
        value = limits[name]
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise common.SetupError('agent.limits.' + name + ' must be finite and positive')
    if limits['run_max_retries'] > 3:
        raise common.SetupError('agent.limits.run_max_retries must be between 0 and 3 (additional attempts)')
    return limits


def validate_model_params(params):
    """Provider and per-model parameters share the same routing/security rules."""
    if not isinstance(params, dict):
        raise common.SetupError("model_params must be a JSON object")
    # Credentials, tool definitions and supervision belong to the runner.
    reserved = {'model', 'model_id', 'api_key', 'api_base', 'base_url', 'api_mode', 'custom_llm_provider',
                'messages', 'system', 'systemInstruction', 'contents', 'tools', 'functions', 'timeout', 'request_timeout', 'num_retries',
                'retry', 'max_retries', 'logger_fn', 'callbacks', 'success_callback', 'failure_callback', 'stream', 'drop_params', 'headers', 'extra_headers', 'client',
                'input', 'previous_response_id', 'conversation', 'instructions', 'include', 'store'}
    if reserved.intersection(params):
        raise common.SetupError('model_params cannot override credentials, routing, tools or runtime supervision')
    def check_nested(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key.lower() in {'api_key', 'authorization', 'x-api-key', 'x-goog-api-key', 'tools', 'functions',
                                   'enable_search', 'web_search', 'input', 'messages', 'previous_response_id',
                                   'conversation', 'instructions', 'include', 'store', 'stream', 'system', 'systeminstruction', 'contents'}:
                    raise common.SetupError('model_params cannot contain credentials or provider-native search/tools')
                check_nested(child)
        elif isinstance(value, list):
            for child in value:
                check_nested(child)
    check_nested(params)
    if 'extra_body' in params and not isinstance(params['extra_body'], dict):
        raise common.SetupError('model_params.extra_body must be an object')
    if 'tool_choice' in params and params['tool_choice'] not in ('auto', 'required'):
        raise common.SetupError('Agent tool_choice must be auto or required')


def merge_model_params(defaults, overrides):
    """Recursively merge dictionaries; scalar/list values replace defaults."""
    result = copy.deepcopy(defaults)
    for key, value in overrides.items():
        if isinstance(result.get(key), dict) and isinstance(value, dict):
            result[key] = merge_model_params(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _provider_entry(config, provider):
    entries = config.get('providers')
    if not isinstance(entries, dict) or not entries:
        raise common.SetupError('Configure providers in bv_config.json')
    seen = set()
    while True:
        if provider in seen:
            raise common.SetupError('Circular provider alias: ' + str(provider))
        seen.add(provider)
        if provider not in entries:
            raise common.SetupError('Unknown provider: ' + str(provider))
        entry = entries[provider]
        if isinstance(entry, dict) and set(entry) == {'alias_of'}:
            provider = entry['alias_of']
            if not isinstance(provider, str) or not provider:
                raise common.SetupError('alias_of must be a nonempty provider name')
            continue
        return provider, entry


def validate_generation_config(config):
    defaults = config.get('generation_defaults', {})
    validate_model_params(defaults)
    for section in ['provider_overrides', 'model_overrides']:
        entries = config.get(section, {})
        if not isinstance(entries, dict):
            raise common.SetupError(section + ' must be an object')
        for name, params in entries.items():
            provider, separator, model = name.partition('/')
            if section == 'model_overrides' and (not separator or not model.strip() or model != model.strip()):
                raise common.SetupError('model_overrides keys must be provider/exact-model-name')
            if section == 'provider_overrides' and separator:
                raise common.SetupError('provider_overrides keys must be provider names')
            canonical, _ = _provider_entry(config, provider)
            if provider != canonical:
                raise common.SetupError('Write overrides under the canonical provider name: ' + canonical)
            validate_model_params(params)
    if 'search' in config:
        validate_search_config(config['search'], config=config)


def resolve_model_config(config, provider, model_name=None):
    """One shared parameter set; all generation uses LiteLLM Responses."""
    canonical, entry = _provider_entry(config, provider)
    required = {'prefix', 'api_base', 'api_key_env'}
    if not isinstance(entry, dict) or set(entry) != required:
        raise common.SetupError('Each providers entry requires only prefix, api_base and api_key_env; use top-level overrides for special parameters')
    prefix, url, env = (entry[k] for k in ['prefix', 'api_base', 'api_key_env'])
    if not isinstance(prefix, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', prefix):
        raise common.SetupError('prefix must be a single nonempty LiteLLM provider prefix')
    if not isinstance(url, str) or url != url.strip() or any(c.isspace() for c in url):
        raise common.SetupError('api_base must be an HTTPS base URL')
    try:
        parsed = urlsplit(url)
        parsed.port
    except ValueError as exc:
        raise common.SetupError('Invalid api_base') from exc
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise common.SetupError('api_base must be HTTPS without credentials, query or fragment')
    if not isinstance(env, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', env):
        raise common.SetupError('api_key_env must be an environment variable name, never a key value')
    validate_generation_config(config)
    params = merge_model_params(config.get('generation_defaults', {}), config.get('provider_overrides', {}).get(canonical, {}))
    params = merge_model_params(params, config.get('model_overrides', {}).get(canonical + '/' + str(model_name), {}))
    validate_model_params(params)
    common.SECRET_ENV_NAMES.add(env)
    return {**copy.deepcopy(entry), 'provider': canonical, 'api_mode': 'responses', 'model_params': params}


def validate_agent_settings(config):
    """Validate search and worker routing before any network or Docker calls."""
    settings = config['agent']
    if set(settings) != {'search_url', 'search_api_key_env', 'worker_image', 'limits'}:
        raise common.SetupError('Configure agent.search_url, search_api_key_env, worker_image and limits in bv_config.json')
    from urllib.parse import urlsplit
    url = settings['search_url']
    if not isinstance(url, str) or any(c.isspace() for c in url):
        raise common.SetupError('Agent search_url must be an HTTPS URL')
    p = urlsplit(url)
    if p.scheme != 'https' or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise common.SetupError('Agent search_url must be HTTPS without credentials, query or fragment')
    env = settings['search_api_key_env']
    if not isinstance(env, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', env):
        raise common.SetupError('agent.search_api_key_env must be an environment variable name')
    common.SECRET_ENV_NAMES.add(env)
    if not isinstance(settings['worker_image'], str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/:@-]*', settings['worker_image']):
        raise common.SetupError('agent.worker_image must be a nonempty Docker image reference')
    return settings


def resolve_models(provider, model, mode='search', *, config=None):
    if mode not in {'search', 'no_browse', 'agent'}:
        raise common.SetupError('Unsupported generation mode: ' + str(mode))
    if not isinstance(model, str) or not model.strip():
        raise common.SetupError('--model must be a nonempty model ID')
    current = config if config is not None else load_config()
    settings = resolve_model_config(current, provider, model)
    if provider != 'deepseek' and model == 'deepseek-v4-pro':
        raise common.SetupError('When changing --provider, also specify its --model; the argument default is deepseek-v4-pro')
    if mode == 'search':
        resolve_search_config(current, settings['provider'], model)
    return {'generation_provider': provider, 'generation_model': model, 'judge_model': common.JUDGE_MODEL}


def validate_search_config(value, *, config=None):
    if not isinstance(value, dict) or set(value) - {'default_params', 'provider_overrides'}:
        raise common.SetupError('search accepts default_params and provider_overrides')
    validate_search_params(value.get('default_params', {}))
    entries = value.get('provider_overrides', {})
    if not isinstance(entries, dict):
        raise common.SetupError('search.provider_overrides must be an object')
    for provider, entry in entries.items():
        if config is not None:
            canonical, _ = _provider_entry(config, provider)
            if canonical != provider:
                raise common.SetupError('Search overrides must use canonical provider names')
        if not isinstance(entry, dict) or set(entry) - {'params', 'supported_models'}:
            raise common.SetupError('Search provider overrides accept params and supported_models')
        validate_search_params(entry.get('params', {}))
        models = entry.get('supported_models')
        if models is not None and (not isinstance(models, list) or not models or
                any(not isinstance(m, str) or not m.strip() or m != m.strip() for m in models)):
            raise common.SetupError('search supported_models must be a nonempty list of exact model IDs')


def validate_search_params(params):
    # Native tools/options are allowed only in this search-specific section.
    if not isinstance(params, dict):
        raise common.SetupError('Search params must be an object')
    forbidden = {'model', 'model_id', 'api_key', 'api_base', 'base_url', 'messages', 'input', 'instructions',
                 'system', 'systeminstruction', 'contents', 'headers', 'extra_headers', 'client',
                 'authorization', 'x-api-key', 'x-goog-api-key', 'timeout', 'request_timeout',
                 'num_retries', 'max_retries', 'retry', 'logger_fn', 'callbacks', 'success_callback', 'failure_callback', 'drop_params', 'stream', 'store', 'previous_response_id', 'conversation'}
    def check(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key.lower() in forbidden:
                    raise common.SetupError('Search params cannot override credentials, routing, prompt or runtime supervision')
                check(child)
        elif isinstance(value, list):
            for child in value:
                check(child)
    check(params)
    if 'extra_body' in params and not isinstance(params['extra_body'], dict):
        raise common.SetupError('Search extra_body must be an object')


def resolve_search_config(config, provider, model):
    value = config.get('search')
    if value is None:
        raise common.SetupError('No native search configuration; use no_browse/agent or configure search')
    validate_search_config(value, config=config)
    canonical, _ = _provider_entry(config, provider)
    override = value.get('provider_overrides', {}).get(canonical, {})
    models = override.get('supported_models')
    if models is not None and model not in models:
        raise common.SetupError('Native search is not configured for model ' + model + '; supported_models: ' + ', '.join(models))
    return merge_model_params(value.get('default_params', {}), override.get('params', {}))
