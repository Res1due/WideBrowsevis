# 生成与评审的推理设置

`bv_config.json` 的 `model_overrides` 按厂商及准确型号配置。覆盖应用于 `no_browse`、`search` 和 `agent` 的生成模型。

- GPT-5.2、GPT-5.4、GPT-5.5、GPT-6 Luna、GPT-6 Sol、DeepSeek V4 Pro 和 DeepSeek Flash 使用 `reasoning.effort: none`。公共请求入口把配置里的 `reasoning_effort` 转成 Responses 的 `reasoning.effort`。
- Claude Opus 4.6/4.7/4.8、Sonnet 4.6 使用 `thinking.type: disabled`。Qwen 3.5/3.6/3.7/3.8 Flash 使用 `enable_thinking: false`。
- 旧版 GPT-5、Gemini 3.8 Flash、Kimi K3.1 Pro 和 GLM-5.3 保留各自的模型默认设置，这些型号没有完整关闭推理的选项。
- L2 与 L3 固定使用 `gpt-6.2-sol`。评审请求省略 `reasoning`，由 OpenAI 选择默认推理强度。评审请求独立于生成参数。

直接生成默认启用 JSON Object，详细兼容性例外见 [模型配置](MODEL_CONFIG.md#直接生成的-json-输出)。所有模型的直接生成兼容仅包含单个 JSON 对象的 Markdown 代码围栏。只有 DeepSeek 的直接生成路径过滤 commentary。DeepSeek 原生搜索若返回的消息全部为 commentary，使用原始 web_search_call 项恢复已取得的搜索结果，再发起一次关闭搜索工具的 JSON 最终提交请求。三种模式共用 `prompts/system.md` 和 `prompts/user.md`，其中包含无法联网时按已知记录填表、未知属性填 null 的要求。数据表、字段和渲染的验收规则沿用原有校验。

关闭推理后的原生搜索行为由服务商决定。历史测试保留运行时的模型与参数。
