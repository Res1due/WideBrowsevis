# 代码架构与阅读顺序

入口是根目录的`run_bv.py`。它把普通命令交给`evaluation.cli`，把容器内的`--worker`交给渲染worker。框架采用普通函数和一个Agent工作区对象，没有插件注册系统或多Agent调度层。

## 目录

```text
evaluation/
├── cli.py                 # 参数解析，不执行评分
├── pipeline.py            # 一次运行、失败重试、阶段状态与结果保存
├── config.py              # 配置/env/prompt读取、参数覆盖和配置校验
├── contracts.py           # 公开实例、属性、提交JSON和代码基本检查
├── common.py              # 路径、常量、异常、JSON和脱敏
├── rendering.py           # 仅为旧实例复核脚本保留的兼容导出
├── requirements.txt       # 宿主Agent与Docker处理环境的统一依赖
├── generation/
│   ├── client.py          # 三个模式共用的唯一LiteLLM Responses入口
│   ├── search.py          # 搜索能力检查与少量例外；调用仍走client
│   ├── native.py          # 公开prompt、模式分发与最终提交解析
│   ├── native_api.py      # 固定评图HTTP、搜索记录与历史原生响应解析
│   ├── agent.py           # smolagents循环、前置检查和子进程监督
│   ├── models.py          # 统一Responses模型创建、日志与重试
│   └── conversation.py    # 思考状态、签名、真实工具消息及Responses条目回传
├── tools/
│   ├── registry.py        # 五个工作工具与自定义final_answer工具的参数、说明
│   ├── web.py             # 公网HTTP检查、DeepSeek Search API搜索、下载与资源登记
│   └── workspace.py       # 本次工作文件、摘要、工具结果、最终提交校验
├── execution/
│   ├── sandbox.py         # 共用的Docker参数、启动、超时与清理
│   ├── rendering.py       # 注入df、执行chart、导出Vega-Lite/HTML/PNG
│   ├── worker.py          # 容器内解析资源，或执行处理数据的Python
│   ├── l2_worker.py       # 隔离Vega采集入口
│   └── chart_probe.js     # Node内读取默认/交互状态的真实图元数据
├── scoring/
│   ├── __init__.py        # 评分公共函数导出
│   ├── _shared.py         # L1集合匹配指标
│   ├── l1.py              # 数据与URL白名单
│   ├── l2.py              # 运行证据采集与单次L2裁决
│   ├── l2_evidence.py     # 表/场景画像、预算控制、全量差分
│   └── l3.py              # 固定模型评图及评分JSON检查
└── docs/                  # 本目录：运行、配置、架构及历史说明
```

## 一次命令如何运行

```mermaid
flowchart TD
    A[run_bv.py] --> B[cli.main 参数解析]
    B --> C[pipeline.run 创建执行ID与管理重试]
    C --> D[pipeline.run_once 单次流程]
    D --> E[config + contracts 读取设置与公开输入]
    E --> F{输入模式}
    F --> G[generation.native 原生搜索或直接生成]
    F --> H[generation.agent 工具循环]
    F --> I[读取已保存submission]
    H --> J[tools 搜索 / 下载 / 解析 / Python / 试绘]
    J --> H
    G --> K[统一三字段提交]
    H --> K
    I --> K
    K --> L[execution.rendering 正式渲染]
    L --> M[scoring L1 / L2 / L3]
    M --> N[保存评分与状态]
    J -. 离线执行 .-> O[execution.sandbox]
    L -. 离线执行 .-> O
```

pipeline持有参考表、参考图代码、L1 policy和白名单。生成端只获得公开的id/query/language/attributes及运行配置；不获得gold、证据或参考评分反馈。

三种模式最终交付相同的`viz_code/data_table/extraction_log`对象，接入同一渲染与评分链路。API调用发生在宿主机的模型/搜索模块；模型生成的Python只在禁网容器中执行。

L2 由 `scoring/l2.py` 组织完整提交图表规范及绘图数据、表摘要、计算样本、运行画像、观察性扰动与一次固定评审裁决；发送前统一估算整份输入tokens并检查预算。`l2_evidence.py` 完成全数据统计、摘要字符预算与程序内全量状态差分；`execution/l2_worker.py` 和 `chart_probe.js` 在禁网 Docker 运行 Vega。无需逐实例规则或字段对齐缓存。L1 仍使用 policy 的作者口径；L3 保持双图评价。流程、产物及证据边界详见 [L2 说明](L2_L3_PLAN.md)。

## 配置怎样生效

`config.load_config()`读取根目录bv_config.json；`load_environment()`读取项目.env但不覆盖已有进程环境；`load_prompts()`读取prompts/system.md、user.md和judge.md。Agent另外读取简短的agent.md。文件位置不受终端当前目录影响。

公共参数顺序：generation_defaults → provider_overrides → model_overrides。search 另外合并搜索专用参数。厂商条目只包含 prefix、api_base、api_key_env。三个模式都通过 client.invoke 调用 litellm.responses()，由 SDK 转换厂商原生协议和统一返回。

Agent 持有同一套 SDK 模型对象，但额外监督步数、超时、重试和工具结果回传。search 不启动 Agent 循环，no_browse 不提供工具。固定评图仍独立使用 OpenAI HTTP，不继承生成参数。完整说明见 [MODEL_CONFIG.md](MODEL_CONFIG.md)。

## 失败、反馈与重试

- contracts检查提交是否合法、表是否非空、代码基本语法等；workspace最终检查还会试渲染。
- 工具返回错误可供Agent自行修正；框架不根据gold反馈缺多少实体或哪里填错。
- pipeline按run_max_retries管理整次重试，当前最多额外3次。开始下一次前清空同ID旧文件，不续接旧工作区。
- 正常完成但分数低不会重试。最后的运行元数据保留次数，用量文件只代表最后一次尝试。
- 格式/执行失败和服务故障仍分开记录；后者不当成模型零分。

Agent支持从工作区文件提交完整表、代码和来源日志，工具读取后返回统一三字段对象。workspace记录每次提交的快照、表哈希、缺失字段和行数变化；再提交时行数减少须提供解释。模型失败后看到的是简短诊断，不是整张表的回显。检查不读取gold，也不保证模型已经覆盖query中的全部数据。详见[FILE_SUBMISSION.md](FILE_SUBMISSION.md)。

## 从哪里开始读

1. `cli.py`和`pipeline.py`：先看一条命令如何完成。
2. `config.py`和`contracts.py`：看输入与参数如何确定。
3. 按模式读`generation/native.py`、`generation/search.py`或`generation/agent.py`；公共连接看`generation/client.py`，Agent模型监督看`generation/models.py`。
4. 工具接口看`tools/registry.py`，实现看`web.py`和`workspace.py`。
5. 代码执行看`execution/sandbox.py`；评分按L1、L2、L3阅读。

根目录cases、prompts、runs和tests保留原位置。实例README跟随实例，prompt也是模型输入，不归入说明文档目录。历史runs中的日志和报告保留原样。

## 修改后如何检查

```sh
python -m unittest discover -s tests
docker build -f Dockerfile.bv -t widevis-bv:local .
docker build -f Dockerfile.agent -t widevis-agent:local .
BV_DOCKER_TESTS=1 python -m unittest tests.test_agent.AgentDocker tests.test_bv.DockerChecks
```

测试中的模型响应使用模拟值，不调用付费API。Docker构建复制所需Python文件，.dockerignore排除说明、密钥、实例和运行记录。已移除未使用的评估器代码指纹函数；本轮不新增哈希、缓存或版本管理机制。

Agent与直接生成共同使用`generation.native.public_prompts`构建公开提示词；模型请求只在实际SDK调用前保存一次完整请求日志。历史运行文件保持原样。
