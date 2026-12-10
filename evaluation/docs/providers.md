# 厂商接入

所有生成模式统一调用 litellm.responses()，厂商协议转换由 LiteLLM 承担。配置在根目录 bv_config.json。

| 配置名称 | LiteLLM prefix | 默认密钥环境变量 |
|---|---|---|
| openai | openai | OPENAI_API_KEY |
| deepseek | openai | DEEPSEEK_API_KEY |
| kimi | openai | MOONSHOT_API_KEY |
| claude | anthropic | ANTHROPIC_API_KEY |
| gemini | gemini | GEMINI_API_KEY |
| qwen | dashscope | DASHSCOPE_API_KEY |
| glm | zai | ZHIPU_API_KEY |

prefix 选择适配器，API 地址仍来自对应 api_base。OpenAI 兼容前缀可以配其他厂商地址，不代表使用 OpenAI 密钥或模型。

每家只维护 prefix、api_base、api_key_env。公共模型参数放 generation_defaults；少量厂商特殊字段放 provider_overrides；准确型号差异放 model_overrides。当前model_overrides为空，不固定推理强度；厂商推理开关及默认关闭型号的例外见[THINKING.md](THINKING.md)。

no_browse 不提供工具；search 使用公共原生搜索工具及少量例外；Agent 使用自建函数工具和 DeepSeek Search API。具体配置与覆盖顺序见 [MODEL_CONFIG.md](MODEL_CONFIG.md)。

更改模型仍使用 --provider、--model、--mode。密钥从环境变量或项目 .env 读取，进程环境优先。固定评审使用 gpt-6.2-sol 和 API 默认推理强度，使用 OpenAI 连接但不继承生成参数。
