# 分层重构记录

> 本文是2026-11-02的重构历史记录。2026-11-03已移除GPT-6 Sol的none覆盖并适配Responses，当前思考配置见[THINKING.md](THINKING.md)。

2026-11-02完成本次整理。目标是让配置、生成、工具、隔离执行和评分各自集中，便于按功能阅读；未加入新的Agent策略或改变评分规则。

## 调整内容

- 根入口run_bv.py保留。命令解析移入cli.py，流程和整次重试移入pipeline.py。
- 配置、环境、prompt读取及配置校验集中到config.py；公开实例和提交检查集中到contracts.py。
- 原生生成和HTTP协议放在generation/native.py、native_api.py；Agent循环和LiteLLM工厂放在agent.py、models.py。
- 原agent_tools.py拆为tools/registry.py、web.py、workspace.py，分别负责工具接口、搜索下载、工作区和最终提交检查。
- 工具与正式渲染共用execution/sandbox.py。处理worker在execution/worker.py，绘图在execution/rendering.py。
- 评分拆为scoring/l1.py、l2.py、l3.py；公共函数仍从scoring包导出。evaluation/rendering.py只保留旧实例复核脚本所需的兼容导出。
- 说明Markdown集中到evaluation/docs；根README-bv.md只保留索引。实例README、prompt和历史runs报告不移动。
- Docker构建覆盖四个Python子包，白名单明确排除说明、缓存、密钥、配置、实例和运行记录。新增子包时须同步更新.dockerignore白名单。
- 实现哈希由顶层glob改为递归rglob，记录所有Python子包。

## 模型配置

同一厂商通过model_overrides按准确模型名覆盖参数，对象递归合并，列表和其他值替换。OpenAI公共配置中已包含gpt-6-sol的reasoning_effort=none，不改变GPT-5等未匹配型号的参数。

```sh
python run_bv.py --case cases/case_008/case.json \
  --provider openai --model gpt-6-sol --mode agent
```

旧openai_gpt6作为alias_of别名指向openai，原命令仍可用，不再重复保存API地址、密钥变量和参数。此配置没有增加Responses推理工具适配，也不表示所有GPT-6型号都已支持。

## 验证结果

- **80项测试全部通过，0跳过**，包括6项真实Docker检查。覆盖所有参考图渲染、离线执行、资源解析、超时清理、Agent模拟修错循环和原生厂商协议等。
- 新增8项检查：准确型号覆盖、递归合并、配置不被修改、危险覆盖拒绝、别名循环/未知目标、参数到达SDK及日志、递归哈希、共享容器边界和清理。
- 评分层11个函数的AST与重构前相同；L3评分JSON校验包含在此检查中。评图API请求仍采用原模板和顺序。
- 对此前DeepSeek和GPT-6的两份真实保存提交重新计算L1/L2，完整结果与原scores.json逐项相同；没有修改旧运行文件。
- 7、8号实例的原有gold/verify.py通过，确认旧复核导入路径仍可用；不等于独立人工来源复核已完成。
- 两套Docker镜像均已重建并检查：包含25个框架Python文件；没有说明文件、旧字节码、密钥、根配置、实例或历史运行记录。
- 本次没有调用付费模型、Tavily或重新执行联网benchmark。测试模型响应均为模拟值，历史重算只读取已保存文件。

可追查记录：[refactor_validation.json](refactor_validation.json)、[完整测试日志](validation/tests.log)、[渲染镜像构建](validation/render-build.log)、[处理镜像构建](validation/agent-build.log)、[7号复核](validation/case_007.log)、[8号复核](validation/case_008.log)。旧agent_validation.json是早期验收历史记录，不替代本次结果。

## 保留的边界

提交仍是完整viz_code/data_table/extraction_log对象；未自动从中间文件替模型补交，未增加交付一致性检查。此前长表重写导致内容遗漏/变化的问题仍存在。

L2仍是原有结构匹配，L3仍比较默认交互截图；本次没有修正默认年份差异。重试仍只针对失败，不因低分重试；同ID覆盖和服务故障不记模型零分的规则保持。

目录、调用图和建议阅读顺序见[ARCHITECTURE.md](ARCHITECTURE.md)。
