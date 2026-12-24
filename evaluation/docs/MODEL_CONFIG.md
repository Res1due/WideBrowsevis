# 统一 LiteLLM 调用与精简配置

三个生成模式现在都调用 `litellm.responses()`。框架只维护一种 input、函数工具和 output 格式，LiteLLM 负责转换到厂商的 Responses、Messages、generateContent 或 Chat Completions。配置不再逐家选择 api_mode，也不再手写推理参数映射。

## 配置结构

```text
bv_config.json
├── language              当前启用的语言路线：zh / en
├── cases_root            公开汇总文件根目录（默认 datasets）
├── reference_root        评测参考目录根路径（默认 reference）
├── providers             厂商连接：prefix / api_base / api_key_env
├── generation_defaults   公共工具选择，不固定推理强度
├── provider_overrides    必要推理开关与SDK许可
├── model_overrides       单型号覆盖，包括已核实的推理关闭选项
├── search                厂商原生搜索及少量例外
├── agent                 工具搜索、执行镜像与限制
├── docker_image          正式渲染镜像
├── judge_model           固定评审模型
└── l2                    运行证据与总输入预算
```

当前公共参数只写一份：

```json
"generation_defaults": {
  "tool_choice": "auto"
}
```

公共设置保留工具选择 auto。已核实的关闭选项写在单型号覆盖中，具体见[推理设置](THINKING.md)。统一入口将 reasoning_effort 转成 Responses reasoning.effort，再由 LiteLLM 完成厂商转换。

## 运行范围

`bv_config.json` 通过 `language`、`cases_root`、`reference_root` 三项自动组合中英文两条路线，单实例与批量运行共用同一套配置：

```json
"language": "en",
"cases_root": "datasets",
"reference_root": "reference"
```

代码中自动按 `<cases_root>/cases_<language>.json` 定位公开汇总文件，按 `<reference_root>/<language>` 定位参考目录（支持相对项目根目录的路径或绝对路径）。只需将 `"language"` 在 `"zh"` 和 `"en"` 之间切换，即可同时切换 `datasets/cases_zh.json` + `reference/zh` 与 `datasets/cases_en.json` + `reference/en`。单实例默认 `--run-mode single`，通过 `--case case_NNN` 指定实例 ID；`--run-mode batch --batch N` 按 `case_NNN` 的 ID 顺序取前 N 个实例，N 必须为正整数，实例不足时提前报错。批量不能带 `--case`、`--submission` 或 `--reevaluate-l2`。`--mode` 仍独立选择三种生成方式，厂商、模型与 Agent 限制适用于本批每个实例。

批量顺序执行，每完成一个实例刷新 `<模型安全名>_<mode>_scores.csv`，并在 `case_NNN/` 下保存实际生成的表、代码、提取日志及 HTML/PNG 图。得分统一为百分制，缺失分数留空；普通失败继续，余额不足停止，未运行实例在 CSV 标记 `not_run`。请求日志、参考图和调试证据不发布到批量结果目录；具体命令、产物和退出码见[运行说明](README-bv.md#批量运行)。

## 厂商连接

```json
"claude": {
  "prefix": "anthropic",
  "api_base": "https://api.anthropic.com",
  "api_key_env": "ANTHROPIC_API_KEY"
}
```

prefix 选择 LiteLLM 适配器，不一定与厂商名称相同。当前 OpenAI、DeepSeek、Kimi 使用 openai 前缀和各自地址，直接发送其兼容的 Responses 请求；Claude 使用 anthropic，Gemini 使用 gemini，Qwen 使用 dashscope，GLM 使用 zai。后三类的原生协议由 SDK 转换，框架不自行构造。

api_base 仍保留在文件里，方便查看、修改地域或服务地址；不要填入 /chat/completions 等完整接口路由。api_key_env 保存环境变量名称，实际密钥从进程环境或项目 .env 读取，已有环境优先。openai_gpt6 仍是 openai 的兼容别名。

新增已有厂商的型号通常只改命令中的 --model，不需要增加型号配置。新增厂商只添加三项连接信息，适配器和服务必须支持本次调用；需要特殊字段时再写覆盖。

## 覆盖优先级

```text
generation_defaults
  → provider_overrides.<厂商>
  → model_overrides.<厂商/准确型号>
  → search 模式追加搜索专用参数
```

对象递归合并，列表和其他值整体替换，不修改原始配置。别名继承实际厂商的覆盖；覆盖键使用实际厂商名。所有覆盖项均校验，包括本次未选择的型号。不能通过覆盖替换密钥、URL、prompt、重试控制或 Agent 工具。

例如只提高一个型号的推理强度：

```json
"model_overrides": {
  "openai/your-model": {"reasoning_effort": "high"}
}
```

上例是指定强度的写法。当前实际配置以 bv_config.json 的 model_overrides 为准。

目前仅保留推理开关及SDK参数许可：

```json
"provider_overrides": {
  "claude": {"thinking": {"type": "adaptive"}, "allowed_openai_params": ["thinking"]},
  "qwen": {"extra_body": {"enable_thinking": true}},
  "glm": {"allowed_openai_params": ["reasoning_effort"]}
}
```

未单独覆盖的 Claude 使用自适应思考，未单独覆盖的 Qwen 开启思考。已测试的可关闭型号通过 model_overrides 关闭。GLM参数许可保留给主动覆盖强度时使用，本身不会设置任何强度。allowed_openai_params是本地SDK选项，不发送给服务端。我们不启用 drop_params，也不在报错后静默换模型；SDK 自动映射的能力仍受具体型号支持范围约束。

## 三个模式怎样使用统一入口

| 模式 | 提供给同一个 Responses 入口的工具 | 其他行为 |
|---|---|---|
| no_browse | 不提供工具，也去掉无工具时无意义的 tool_choice | 一次生成最终三字段 JSON |
| search | 公共 web_search 或厂商搜索例外 | 由厂商执行原生搜索，不启动本地 Agent 循环 |
| agent | 六个自定义函数工具 | smolagents 循环，DeepSeek Search API、下载、Python 和 Docker 由框架执行 |

三个模式使用同一套参数合并；默认不传推理强度，厂商开关和主动添加的型号覆盖仍生效。store=false 由框架控制。Agent 额外请求 reasoning.encrypted_content，并回传完整输出条目、函数调用 ID 和工具结果；SDK 将这些还原成各厂商所需的推理内容及签名。

统一入口并不意味着所有模型都拥有相同能力。SDK 需要能支持所选型号、字段和工具；原生搜索缺少映射时提前报错，不把 search 静默变成 no_browse。

## 搜索例外

search.default_params 只声明一份 tools=[{type:web_search}]。在 search.provider_overrides 下仅记录差异：

| 厂商 | 保留的搜索例外 |
|---|---|
| DeepSeek | supported_models 仅 deepseek-v4-pro；原生搜索使用普通文本输出，若只有 commentary 则恢复服务器搜索上下文并请求 JSON 最终提交 |
| Kimi | 请求返回 web_search_call.action.sources |
| Qwen | 使用 extra_body.enable_search=true，不提供通用 web_search 工具；JSON 对象格式由直接生成入口统一设置 |
| GLM | 通过 extra_body.tools 传原生 web_search，search_engine=search_pro、search_result=true |

OpenAI、Claude、Gemini 不再保存原生搜索协议、路径或工具名称，由 LiteLLM 转换。其他厂商可继承公共工具声明；若 SDK 无对应映射则需显式搜索例外或扩展适配，不能承诺任意 API 都无配置接入。

搜索例外只能改搜索参数，不能改认证、地址、输入内容或运行限制。no_browse 和 Agent 不读取搜索例外来启用搜索。新运行读取新配置，已开始的运行和历史结果不受影响。

## 调用代码与记录

以下请求、轨迹及用量文件说明适用于单实例运行；批量运行仅保留上节列出的产物与汇总 CSV。

- config.py：配置读取、别名、公共参数及覆盖合并。
- generation/client.py：共用连接、规范化参数及唯一的 litellm.responses 调用。
- generation/search.py：搜索能力检查及特殊参数合并，不再发送独立 HTTP 请求。
- generation/native.py：公开 prompt、两个直接生成模式和最终提交解析。
- generation/models.py：Agent 的日志、预算、超时和重试。
- generation/conversation.py：完整输出条目和工具结果回传。
- generation/native_api.py：固定评图的 HTTP，以及可见搜索记录和历史原生响应解析。

保存的 generation_request.json 是交给 LiteLLM 的参数，不等同于厂商最终 HTTP 字段。generation_settings.json 保存合并后的有效配置。generation_raw_response.json 保存 SDK 规范化响应；SDK 提供原生响应日志时，provider_responses 中同时保留这些响应。搜索记录从规范化结果及可见原生记录中提取，不保证是完整浏览轨迹。密钥与 SDK logger_fn 不写入请求文件。

API 返回未解决的客户端函数调用、要求续接的 pause_turn，或明确搜索服务错误时，直接模式记录为服务/协议未完成，不自动启动 Agent。截断、无效 JSON 仍保留失败，不补写答案。

## SDK 与依赖

LiteLLM 的 Responses 接口需要 mcp 作为 Python 依赖，不启用 MCP 服务。依赖清单见 `evaluation/requirements.txt`。

框架统一选择 SDK 的 HTTP transport，设置 EXPERIMENTAL_OPENAI_BASE_LLM_HTTP_HANDLER=true，以避免其旧 OpenAI-client 路径在兼容厂商上产生不受框架控制的隐藏重试。七家 HTTP 边界测试验证了实际请求次数；重试仍由现有监督逻辑管理。

新版 SDK 自身默认参数可能与旧版不同：例如实测 Claude SDK 会补入较大的 max_tokens，框架仍不为 Agent 配置输出上限。search/no_browse 默认输出上限于2026-11-05从32768提升至65536，仍为900秒请求超时；该输出预算包含模型思考与最终答案。固定评图保留4096输出上限。温度等未明确配置的字段由 SDK/服务决定，应以实际运行记录为准。

## 保留的运行约束

运行限制集中在 `bv_config.json → agent.limits`，与厂商model_params分开：

```json
"limits": {
  "max_steps": 150,
  "run_max_retries": 3,
  "timeout_seconds": 1200,
  "model_timeout_seconds": 120,
  "model_max_retries": 2,
  "tool_timeout_seconds": 120,
  "http_timeout_seconds": 30,
  "search_max_retries": 2,
  "history_steps": 12
}
```

| 字段 | 含义 |
|---|---|
| max_steps | 最多模型决策步骤。一次可调用多个工具，不等于网页数。 |
| run_max_retries | 整次Agent测试失败后的额外重试次数，整数0–3；3表示首次执行后最多再试3次，总计4次。仅由配置控制。 |
| timeout_seconds | Agent生成及工具处理的总时限，秒；不含后续独立正式评分。 |
| model_timeout_seconds | 每次模型请求的超时上限，且不得超过本次运行剩余时间。 |
| model_max_retries | 可重试模型错误的额外重试次数；2表示最多尝试3次。 |
| tool_timeout_seconds | 每次Docker解析、Python处理或试绘图的超时上限，也受剩余总时限约束。 |
| http_timeout_seconds | 搜索请求、单个下载请求的HTTP超时参数，秒，也受剩余总时限约束；不是整个批次下载的统一截止时间。 |
| search_max_retries | DeepSeek Search API可重试错误的额外重试次数，不自动给普通下载增加重试。 |
| history_steps | 每次请求保留最近多少组完整行动/观察；原始任务和工作区摘要仍保留，完整轨迹继续存盘。 |

默认值现在来自配置，CLI不再重复写步数和时限的默认值。优先级为：显式命令行参数覆盖配置；未指定则读取配置。以下只覆盖本次运行，不回写文件：

```sh
python run_bv.py --case cases/case_004/case.json \
  --provider deepseek --model deepseek-v4-pro --mode agent \
  --agent-max-steps 150 --agent-timeout 2400
```

单实例运行将实际生效限制保存在run.json和agent/settings.json，并保留原始配置快照。更大的history_steps会增加输入长度，更多步骤和重试可能增加调用次数，均不能保证模型完成任务。最近实际失败原因见 [FAILURE_REVIEW.md](FAILURE_REVIEW.md)。

每次 Agent 尝试使用独立的步数和时间预算。最后一步保留给已有结果的提交，收尾提醒和强制提交都计入预算。未能有效提交时仍按 run_max_retries 控制整题重试。详见 [Agent 停止机制](AGENT_GUIDE.md#9-覆盖上下文和停止机制)。



正式渲染镜像仍为 widevis-bv:local，Agent 工具镜像仍为 widevis-agent:local；固定评审模型是 gpt-6.2-sol，推理强度使用 API 默认值。生成端公共参数和覆盖不会改变评图参数或评分公式。

## 验证

历史七家最终HTTP检查覆盖过三个模式、统一low、高档位覆盖、地址与密钥变更、工具选择和受控重试；当前默认强度设置及重新验收见[THINKING.md](THINKING.md)。实际 smolagents 两轮循环检查推理内容、Claude/Gemini 签名和函数结果 ID。Docker 检查验证文件提交、禁网、渲染及清理。API 响应使用模拟数据，不等于所有服务端和型号已经完成真实联网验收。最终验收 116 项全部通过，包含 7 项真实 Docker 检查；日志见 [unified-litellm-tests.log](validation/unified-litellm-tests.log)。

可重复运行验证：

```sh
BV_DOCKER_TESTS=1 LITELLM_LOCAL_MODEL_COST_MAP=True python -m unittest discover -s tests -v
```


### L2 输入预算

`l2.input_tokens` 默认260000，是整个评审请求唯一的输入大小硬上限，包含完整绘图代码、图表规范和绘图数据、其他证据、提示词与输出格式约束，另计1024 tokens协议余量。代码不再按probe_chars截取前缀。`table_chars`、`probe_chars`、`perturbation_chars` 是对应证据的软压缩目标：尽量缩减可选样本，必需结构或列统计压不下去则保留，不因局部超目标中止，也不截断完整规范。超出总token预算保存证据但不调用API，报告评估未完成；小实例只发送实际内容，预算不是固定花费。实际tokens以 `l2_judge_api.json` 记录的服务端用量为准。评分模型、三个维度及其权重不变。

### Agent 独立搜索（2026-11-25）

Agent 统一调用 DeepSeek 独立搜索接口，与生成模型厂商无关；不要求主模型为 DeepSeek。`agent.search_url` 为 `https://api.deepseek.com/v1/tools/search`，`agent.search_api_key_env` 为 `DEEPSEEK_API_KEY`。地址可配置，但请求/返回格式固定为 DeepSeek Search API，不能只换 URL 就接入其他协议。`search` 模式的原生搜索配置不受影响。原来的 Tavily 密钥不再使用；无需删除用户全局环境变量。

固定请求 `count=5, need_content=false`，对话摘要上限800字符，原始结果保存在本轮 `agent/search_*.json`。HTTP 402 立即停止；408、429、5xx 与网络错误按 search_max_retries 重试。普通文件下载仍直接获取原始字节，不使用厂商 Markdown 抓取替代 CSV/XLSX/API 响应。


## 直接生成的 JSON 输出

No Browse 与 Search 共用 JSON Object 默认策略，LiteLLM 将 Responses `text.format` 映射到原生参数。Agent 仍通过最终提交工具提交，API 级格式不应用于 Agent。所有模式维持原有提交校验。

| 厂商 | No Browse | Search | 依据 |
|---|---|---|---|
| OpenAI | JSON Object | JSON Object | [JSON mode](https://developers.openai.com/api/docs/guides/structured-outputs)，[Web search](https://developers.openai.com/api/docs/guides/tools-web-search)。组合的真实 API 回归待验证。 |
| Gemini | JSON MIME | JSON MIME（Gemini 3/4） | [Structured outputs with tools](https://aistudio.google.com/docs/structured-output#tools) 明确支持 Gemini 3/4 与搜索组合，仍为预览功能，当前 SDK 映射经离线检查。 |
| Qwen | JSON Object | JSON Object | [结构化输出](https://help.aliyun.com/zh/model-studio/qwen-structured-output)，3.8 Flash 已实际验证 JSON 与 enable_search 可同时发送并生成合法提交，搜索命中另行评估。 |
| DeepSeek | JSON Object | 普通文本；必要时恢复搜索结果并请求 JSON 最终提交 | [JSON mode](https://api-docs.deepseek.com/guides/json_mode/) 描述空格替换行为，项目已复现搜索中间正文被屏蔽。 |
| Claude | 普通文本 | 普通文本 | [Structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs) 提供 JSON Schema，引用与 JSON Schema 不兼容。统一采用 JSON Object 时保留现有路径。 |
| Kimi | 普通文本 | 普通文本 | [Responses API](https://platform.kimi.com/docs/api/responses) 说明文本配置与原生搜索，但未确认当前型号的 JSON Object 具体支持及组合兼容性。 |
| GLM | 普通文本 | 普通文本 | 当前固定 LiteLLM zai 适配器对 glm-5.3 明确拒绝 response_format；[智谱模型文档](https://docs.bigmodel.cn/cn/guide/models/vlm/glm-5.3-flash) 提及结构化输出，不能据此确认当前接入路径。 |

上表为请求策略而非全部服务端实测结论。旧实验保留原配置和结果。所有直接生成兼容单层 Markdown JSON 围栏，拒绝多对象、非有限数值及其他不合法 JSON。未确认的组合应在真实小样本回归后再用于全量实验。
