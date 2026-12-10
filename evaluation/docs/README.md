# 框架说明索引

所有框架说明集中在本目录。Python实现位于上一级及其子包；实例的README和模型使用的prompt仍保留原位置。

| 想了解什么 | 阅读文档 |
|---|---|
| 目录、调用关系、从哪里开始读代码 | [ARCHITECTURE.md](ARCHITECTURE.md) |
| 如何安装、运行、查看评分和产物 | [README-bv.md](README-bv.md) |
| API地址、密钥变量、模型参数覆盖、预算和重试 | [MODEL_CONFIG.md](MODEL_CONFIG.md) |
| 统一入口重构前的历史参数与真实验收审计 | [CONFIG_AUDIT.md](CONFIG_AUDIT.md) |
| 当前统一入口的回归结果（含Docker） | [unified-litellm-tests.log](validation/unified-litellm-tests.log) |
| 各模型思考默认、开启方式与多轮回传 | [THINKING.md](THINKING.md) |
| Agent工具、Docker处理、上下文和文件保存 | [AGENT_GUIDE.md](AGENT_GUIDE.md) |
| 大表从文件提交、修图时保留数据、提交检查 | [FILE_SUBMISSION.md](FILE_SUBMISSION.md) |
| 三种模式与独立原生搜索的协议 | [providers.md](providers.md) |
| L2运行证据、单次裁决与L3边界 | [L2_L3_PLAN.md](L2_L3_PLAN.md) |
| 历史失败与证据 | [FAILURE_REVIEW.md](FAILURE_REVIEW.md) |
| 本次重构范围与验证结果 | [REFACTOR_REPORT.md](REFACTOR_REPORT.md) |

命令从项目根目录执行：

```sh
python run_bv.py --help
python run_bv.py --case cases/case_008/case.json \
  --provider deepseek --model deepseek-flash --mode agent
python run_bv.py --case cases/case_008/case.json \
  --provider openai --model gpt-6-sol --mode agent
```

后两条会调用付费模型和DeepSeek Search API，须已配置密钥并启动Docker。`--help`只展示命令，不调用API。
