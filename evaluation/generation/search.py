"""Search capability and provider exceptions; transport belongs to LiteLLM."""
from __future__ import annotations
from .. import common, config as configuration
from . import client


def request(config, settings, model, items, route):
    special = configuration.resolve_search_config(config, settings['provider'], model)
    tools = special.get('tools', [])
    extra = special.get('extra_body', {})
    if not (tools or extra.get('enable_search') is True or extra.get('tools') or 'web_search_options' in special):
        raise common.SetupError('search configuration does not enable any native search capability')
    if any(tool.get('type') in {'web_search', 'web_search_preview'} for tool in tools):
        # LiteLLM can otherwise silently discard a derived search option when
        # bridging to a provider that has no built-in-search mapping.
        client.prepare_sdk()
        import litellm
        from litellm.utils import ProviderConfigManager
        native = ProviderConfigManager.get_provider_responses_api_config(
            provider=settings['prefix'], model=model, api_base=settings['api_base'])
        supported = litellm.get_supported_openai_params(model=model, custom_llm_provider=settings['prefix'])
        if native is None and (supported is None or 'web_search_options' not in supported):
            raise common.SetupError('LiteLLM has no native-search mapping for this provider/model; configure an explicit search provider override')
    return client.request(settings, route, items, extra_params=special)
