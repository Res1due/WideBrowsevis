# 配置应用检查记录

> 本文保留统一low时期的历史审计。当前已取消固定强度，推理开关、例外与新验收见[THINKING.md](THINKING.md)。

> 历史审计：以下结果针对统一配置重构前的实现。当前三个模式共用顶层 providers，旧 agent.providers 和 api_urls 已迁移，现行结构见 [MODEL_CONFIG.md](MODEL_CONFIG.md)。

检查日期：2026-11-03。配置及生产代码保持原样；新增了可复用的配置检查测试、审计记录和本说明。

本次区分三件事：配置被框架读取、字段进入最终HTTP请求、真实服务端接受请求。前两项通过模拟HTTP响应验证，第三项用本地已有密钥做最小工具调用。服务端接受参数不等于能证明其内部推理预算或任意型号的兼容性。

## 检查范围与方法

使用当前smolagents/LiteLLM及真实模型工厂，只在`httpx.Client.send`拦截最后一步，检查最终URL、认证来源、原生请求正文、工具定义和超时。不同于model_request日志，这是完成SDK适配后的HTTP请求结构。

覆盖7家厂商及GPT别名，共14组配置：OpenAI的GPT-6 Sol、GPT-5、GPT-5.2及别名，DeepSeek Flash/V4 Pro，Gemini 3.8 Flash，Kimi K3.1 Pro，Qwen3.8 Flash，GLM-5.3，以及配置中全部4个Claude覆盖型号（Sonnet 4.6、Opus 4.6/4.7/4.8）。型号名由CLI输入，配置未枚举全部可用模型，故该检查不能证明任意新旧型号都兼容。

共57个Agent检查场景、71个模拟HTTP请求，包括默认值、修改配置、型号覆盖、429重试和Qwen开关；另对原生路径的7个api_urls各检查默认及修改后的URL，共14次模拟请求。这些模拟检查不消耗模型API额度。

## 厂商参数结果

| 配置 | 最终HTTP中的推理字段 | 工具选择 | 本次真实调用 |
| --- | --- | --- | --- |
| OpenAI及openai_gpt6别名 | `reasoning.effort=low` | `tool_choice=auto` | GPT-6 Sol、GPT-5、GPT-5.2均接受并返回audit_echo调用；别名只做本地等价验证 |
| DeepSeek | 顶层`reasoning_effort=low` | `tool_choice=auto` | Flash、V4 Pro均接受并返回工具调用 |
| GLM | 顶层`reasoning_effort=low` | `tool_choice=auto` | GLM-5.3接受并返回工具调用 |
| Gemini | `generationConfig.thinkingConfig.thinkingLevel=low` | `toolConfig.functionCallingConfig.mode=AUTO` | 3.8 Flash被余额不足阻断，未取得成功响应 |
| Claude | `output_config.effort=low`；4个指定型号均带`thinking.type=adaptive` | `tool_choice.type=auto` | 当前未配置ANTHROPIC_API_KEY，仅完成HTTP构造检查 |
| Kimi | 顶层`reasoning_effort=low` | `tool_choice=auto` | 当前未配置MOONSHOT_API_KEY，仅完成HTTP构造检查 |
| Qwen | 顶层`reasoning_effort=low`及`enable_thinking=true` | `tool_choice=auto` | 当前未配置DASHSCOPE_API_KEY，仅完成HTTP构造检查 |

七家配置均通过最终HTTP构造检查，没有发现当前已配置的推理字段在传递中被静默丢弃。表中“真实调用”只代表该小请求与当前账户可用，不代表完成完整实例或正式能力评测。

## 修改配置是否生效

逐组修改配置后重新经过工厂及真实SDK，验证以下变化：

| 配置字段 | 验证结果 |
| --- | --- |
| `api_mode`、`litellm_prefix` | 当前Responses/OpenAI兼容/Anthropic/Gemini分别得到对应URL、消息和工具结构。修改协议仍须匹配服务与参数，不能任意组合 |
| `api_base` | 改成模拟服务地址后，最终请求发往新地址 |
| `api_key_env` | 改成另一个变量名后，最终认证使用该变量提供的测试值；不记录任何真实密钥 |
| 推理强度 | low改成high后，最终原生字段同步变化 |
| `tool_choice` | auto改成required后，分别得到required、Claude的any、Gemini的ANY。仅验证传递；特定型号/思考模式是否接受强制工具仍受厂商限制 |
| `model_overrides` | 按准确模型名合并；覆盖为high后最终请求为high，现有Claude adaptive设置同时保留 |
| `alias_of` | openai_gpt6继承openai，读取相同接口与参数 |
| `allowed_openai_params` | 被LiteLLM本地参数校验消费，不作为字段发送给厂商；Claude的thinking放行项有效 |
| `extra_body` | OpenAI兼容路径将其中字段合并到HTTP正文顶层，厂商不会收到extra_body外壳 |
| Qwen `enable_thinking` | 从true改为false，HTTP正文也变为false；不能据此认定同时设置effort时的服务端语义 |
| `model_timeout_seconds` | 默认120秒进入最终HTTP的connect/read/write/pool超时；改为7.5秒后四项同步变化。剩余总预算更短时会取更短值 |
| `model_max_retries` | 改为1后，模拟429得到首次加一次重试，共2个HTTP请求，未发现SDK额外叠加429重试 |
| `api_urls` | 七家原生路径均读取该表，修改后URL同步变化；Gemini模型名插入占位符。该检查不证明所有服务端认证或原生搜索功能均可用 |

## 需要注意的结果

1. **Claude仍存在SDK自动补的输出上限。** 项目配置没有max_tokens，工厂也没有注入，但当前LiteLLM 1.80.0的AnthropicConfig默认补入`max_tokens=4096`。因此“项目没有配置上限”不等于“最终请求没有上限”。本次只检查，未修改SDK、输出预算或生产配置。
2. **Agent参数没有覆盖到原生模式。** `agent.providers`仅被Agent使用；search/no_browse由generation/native.py独立构造请求，使用api_urls，生成输出上限仍是32768。固定评图由scoring/l3.py构造请求，仍使用固定模型和4096输出上限，不继承Agent的low等参数。
3. **Gemini账户余额阻断真实验收。** 上游返回402及预付款耗尽信息；旧LiteLLM包装成APIConnectionError/status 500，当前重试逻辑因此按暂时故障重试2次。配置的重试次数确实生效，但对该余额错误重复请求没有帮助。
4. **三家缺少本地密钥。** Claude/Kimi/Qwen当前无法通过真实运行的前置检查。模拟检查可验证字段传递，不能代替真实API验收；已有密钥的其他厂商也不代表余额、权限或所有型号永远可用。
5. **参数到达不等于内部语义可观察。** 六个成功的最小调用均返回工具调用；接口通常不完整回显其实际推理档位。reasoning_tokens随题目变化，不能用一个小请求反推出固定low预算。

## 全局配置的消费者

| 字段 | 使用位置与作用 |
| --- | --- |
| `docker_image` | pipeline与Agent试绘/最终检查调用execution.rendering，参考及正式提交共用渲染镜像 |
| `agent.worker_image` | Agent预检查及workspace.docker_job，供资源解析和run_python使用 |
| `judge_model` | pipeline选择固定评图模型；load_config强制等于当前固定模型，随意改名会报错 |
| `agent.search_url` | tools.web.search发往该 DeepSeek Search API 地址；模型可选择不调用搜索 |
| `agent.search_api_key_env` | 搜索密钥环境变量名，当前为 DEEPSEEK_API_KEY；与生成厂商独立 |
| `max_steps` | smolagents行动步数及模型决策预算，CLI可覆盖 |
| `timeout_seconds` | 父进程监督Agent总时限，CLI可覆盖；不包含后续正式评分 |
| `run_max_retries` | pipeline整轮重试，3表示首次加最多3次；每次清空本执行ID的旧尝试文件 |
| `model_timeout_seconds`、`model_max_retries` | 模型请求超时及额外重试次数 |
| `tool_timeout_seconds` | Docker处理工具与Agent试渲染的时限，并受剩余总预算约束 |
| `http_timeout_seconds`、`search_max_retries` | 网页下载/搜索HTTP超时及搜索额外重试次数 |
| `history_steps` | 保留最近若干组行动与对应工具结果；原始任务及工作区摘要保留 |

这些消费者由代码检查和现有行为测试共同覆盖。完整回归101项通过，包括7项真实Docker检查，无跳过；模型API在回归中均被模拟。没有为检查篡改参考答案、扩大白名单或更改评分。

## 复查入口

- 测试代码：`tests/test_config_application.py`。
- 参数构造及逐请求证据：[config-application-audit.json](validation/config-application-audit.json)。
- 六项配置审计测试：[审计日志](validation/config-application-audit.log)。
- 101项完整回归：[回归日志](validation/config-application-regression.log)。
- 真实最小调用：[报告](../../runs/config_audit_live_20261103T061917Z/report.json)，各模型子目录中的agent/model请求、响应及errors文件可复查。此次仅请求工具调用，不执行该工具、不搜索、不绘图或评分。

复跑模拟配置审计：

```sh
python -m unittest tests.test_config_application -v
```

最终HTTP请求中使用的是临时测试密钥；持久化证据只保留“是否使用所选环境变量”和认证字段名，不包含密钥值。
