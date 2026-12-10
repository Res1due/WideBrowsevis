# 第一版 Agent：实现报告与小白使用说明

本文介绍第一版 Agent；2026年11月25日起，当前搜索后端改为 DeepSeek 独立 Search API。文末历史验收中的 Tavily 记录保留原样。它增加的是 `--mode agent`，原来的原生搜索、NoBrowse和评分规则继续保留。最终验收记录见文末及 `agent_validation.json`。

## 1. 先理解分工

可以把运行过程理解为“研究员、搜索员、下载员、计算工作台、阅卷程序”。

| 部件 | 做什么 | 在哪里 |
| --- | --- | --- |
| GPT-5 | 决定下一步搜什么、读取什么、写什么代码 | 远程模型API |
| smolagents ToolCallingAgent | 将模型提出的工具调用交给对应函数，并把结果放回对话 | 本地Conda Python |
| DeepSeek Search API | 搜索公开网页，返回标题、链接和摘要 | 独立搜索API |
| 下载工具 | 真的获取网页、PDF、Excel、CSV、JSON/API响应 | 本地受控HTTP函数 |
| 处理工作台 | 解析文件、执行模型写的Python、生成中间数据 | 本地Docker临时容器 |
| 绘图与评估 | 正式渲染，再算L1/L2并用固定GPT模型算L3 | 本地程序、Docker及评图API |

不是整个Agent都装进Docker，也没有在本机部署GPT-5。模型负责提出行动，本地程序负责执行有边界的工具。Python环境中运行的工具函数是我们写的；模型传入的任意Python只在受限容器执行。

```text
公开case.json → Agent反复选择工具 → 文件逐步保存 → 试运行与修错
             → 最终文件交付 → 原有正式渲染 → L1/L2/L3
```

## 2. 实现了什么，文件在哪里

| 文件 | 职责 |
| --- | --- |
| `evaluation/generation/agent.py` | 前置检查、多轮Agent、上下文窗口、最终检查、总时限监督 |
| `evaluation/generation/models.py` / `evaluation/config.py` | 通用模型工厂，以及集中配置/运行限制，保留CLI覆盖 |
| `evaluation/tools/registry.py`、`web.py`、`workspace.py` | 分别负责工具定义、搜索下载、工作区与最终提交校验 |
| `evaluation/execution/worker.py` | 容器内解析PDF/XLSX/HTML/JSON/CSV，或执行模型给出的Python |
| `evaluation/cli.py`、`pipeline.py` | 分别负责命令解析和完整流程/重试编排 |
| `evaluation/execution/sandbox.py`、`rendering.py` | 共享Docker边界，以及正式/试渲染 |
| `prompts/agent.md` | 简短执行说明；Agent任务内容直接复用system.md和user.md |
| `bv_config.json` | 地址、固定评图模型、渲染镜像和Agent处理镜像 |
| `Dockerfile.agent` | 基于原渲染环境构建文件处理镜像 |
| `evaluation/requirements.txt` | 统一固定宿主Agent和容器解析依赖 |
| `tests/test_agent.py` | 工具、隔离、预算、最终提交和真实Docker修错循环检查 |

早期Agent第一版仅用OpenAI验收；当前Agent通过providers通用模型工厂选择厂商，已预置七家。后续曾运行OpenAI和DeepSeek的真实任务，但并不意味着其他厂商或所有型号都已通过联网验收。协议限制见MODEL_CONFIG.md。

## 3. 三种模式的区别与实验控制

| 模式 | 是否多轮客户端工具调用 | 搜索来源 |
| --- | --- | --- |
| `no_browse` | 否 | 不提供搜索 |
| `search` | 否；由厂商原生服务管理内部搜索 | 各厂商原生搜索 |
| `agent` | 是，循环由smolagents管理 | 统一DeepSeek Search API |

Agent发给模型的工具全部是普通 `function`：search、fetch、read_resource、run_python、render_chart，以及结束用的final_answer。不注册厂商 `web_search`，也不让DeepSeek Search API额外生成一个答案。真实序列化请求的工具类型有自动检查。

统一搜索服务有利于控制工具条件，但不能消除网页更新、模型提问方式及运行顺序带来的差异。模型生成同一个搜索问题还是不同问题，本身就是待比较的能力。请求、响应和下载版本都需要保留。

## 4. 如何准备环境和运行

在已有Conda环境中：

```sh
conda activate widesearchvis
python -m pip install -r evaluation/requirements.txt
open -a Docker
```

当前固定为 smolagents 1.26.0、LiteLLM 1.106.6，补齐 mcp==2.2.0 供 SDK 导入使用；不启用 MCP 服务。旧版曾因缺少该依赖而退回 LiteLLM 1.80.0，本次统一入口已经重新验证并更新固定版本。

`evaluation/requirements.txt`同时用于宿主环境安装和`Dockerfile.agent`构建，按注释区分调度与文件解析依赖。容器会额外安装Agent SDK，换取单文件维护；实际模型调用仍在宿主进程执行，工具容器仍禁网且不传API密钥。pandas、Altair及渲染器的版本继续由`Dockerfile.bv`固定，Agent镜像继承该基础环境。

首次构建或修改容器内部程序、依赖后构建镜像；先构建渲染环境，再构建处理环境：

```sh
docker build -f Dockerfile.bv -t widevis-bv:local .
docker build -f Dockerfile.agent -t widevis-agent:local .
```

已有正确镜像时不用每次重建。宿主代码修改通常不需要重建镜像；`agent_worker.py`或容器库改变时需要重新构建处理镜像。

准备生成厂商密钥和 DEEPSEEK_API_KEY（供独立搜索使用；生成模型也用 DeepSeek 时共用该密钥），固定评图仍需OpenAI密钥。不要把密钥发到聊天、写入JSON配置或提交到代码中：

```sh
export OPENAI_API_KEY='你的OpenAI密钥'
export DEEPSEEK_API_KEY='你的DeepSeek密钥'
```

也可以保存到项目根目录 `.env`，已有环境变量优先。终端export只影响当前终端及其子进程；写入自己的shell启动文件后，新终端才会自动加载。项目.env由程序读取，不会反过来修改系统环境。

运行6号实例：

```sh
python run_bv.py \
  --case cases/case_006/case.json \
  --provider openai --model gpt-5 --mode agent
```

默认从bv_config.json的agent.limits读取（当前300步、1800秒），可由命令行显式覆盖：

```sh
python run_bv.py --case cases/case_006/case.json \
  --provider openai --model gpt-5 --mode agent \
  --agent-max-steps 300 --agent-timeout 1800
```

预算参数只在agent模式使用。30分钟指Agent搜集与交付阶段，之后独立的正式渲染和评分不包含在这30分钟中。一次决策可能含多个工具调用，因此300步不等于100次网页访问；API网络重试另记。

重评已保存最终提交仍使用原命令，不会重新搜索：

```sh
python run_bv.py --case cases/case_006/case.json \
  --submission runs/实际运行ID/submission.json
```

## 5. 统一模型配置

根目录 bv_config.json 的 providers 每家仅保留 prefix、api_base、api_key_env。generation_defaults目前仅设置工具选择，不固定推理强度；厂商差异放 provider_overrides；准确型号差异放 model_overrides，当前为空。

Agent、no_browse 和 search 共用 generation/client.py 的 litellm.responses() 入口。LiteLLM 负责厂商请求转换，Agent 仍使用自建函数工具和 DeepSeek Search API，不使用 search 的厂商搜索例外。API 地址和密钥从连接配置读取，不把密钥放进 JSON。

LiteLLM 固定升级为 1.106.6；smolagents 保持 1.26.0。字段说明、完整示例、覆盖优先级与 SDK 运行约定见 [MODEL_CONFIG.md](MODEL_CONFIG.md)。

## 6. 每个工具怎样工作

### 搜索search

把查询交给DeepSeek Search API，请求参数为count=5、need_content=false，关键词长度为1至128字符；优先返回summary，缺少时使用snippet；对话里每条摘要限制800字符，完整搜索响应另存JSON。可以继续搜索、下载或重新读取落盘的文件，不必让长网页永远占据上下文。

### 下载fetch

一次可传1—10个公开URL，按项返回成功或错误。下载保存的是实际响应字节，登记原URL、重定向后URL、类型、大小、采集时间及SHA-256。50MB以上单个资源会被拒绝；原URL的成功下载在本次运行内复用，不反复下载相同文件。

API也只是HTTP资源。工具不会自动猜测所有网站的分页约定，模型必须查看API元数据、继续请求后续页，并记录是否完整。HTTP403、连接失败、解析失败不等于来源NA。

### 读取read_resource

下载时不把全文直接塞给模型。先用资源ID访问，例如R0001；PDF可以查物理页 `page:39` 或 `forms`，XLSX先列工作表再用 `sheet:工作表名`，JSON可用 `json:/1/0` 定位记录。文本可按offset分页返回。

解析库在Docker里运行，不在宿主直接执行下载文件。PDF返回pypdf文本、版面文本和表格；扫描件OCR、完整浏览器自动化、登录网站及被反爬拦截后的绕过不属于第一版功能。

### Python处理run_python

模型传多行代码。宿主只保存代码并调用Docker，容器内部才执行compile/exec。可读 `/resources`，可写 `/work`；变量不会跨调用保留，文件会保留。

例如第一次把数据写入 `/work/data_table.json`，第二次新容器读取这个文件补数据。普通处理工具不自动提供df；绘图阶段才按统一契约把提交表注入df。

### 试渲染render_chart

读取工作区表和代码，先做语法及契约检查，再调用与正式提交相同的渲染镜像。失败返回错误，模型自己修改代码。它能看到自己的预览路径，但没有参考图、分数或正确答案；第一版没有额外VLM替它看图纠错。

## 7. Docker会删除什么，文件留在哪里

```text
runs/<运行ID>/
├── run.json / scores.json / error.json
├── submission.json / data_table.json / viz_code.py   # 有有效最终交付时产生
├── generated/ / reference/                          # 正式渲染后产生
└── agent/
    ├── settings.json / public_input.json / instructions.md / task.txt
    ├── model_0001_request.json / model_0001_response.json
    ├── model_0001_errors.json                       # 出现错误时
    ├── search_*.json / events.jsonl / usage.json
    ├── resources.json / resources/                 # 下载原件及索引
    ├── work/                                      # 模型中间文件，可持续补充
    ├── trials/                                    # 试渲染产物
    ├── worker_*.log
    ├── status.json / final_submission.json         # 分别为终态与有效交付
    └── tmp/                                       # 仅调用暂存，结束时清理
```

不是所有文件一开始就存在：没有最终提交时不会有submission.json，没有评分就不会有正式分数。

每次执行或解析启动临时容器，使用 `--rm`；正常完成自动删除。单工具默认最多120秒，超时主动删除容器。总时限由父进程监督，超过预算终止Agent子进程，并按本次唯一标签清理处理/试渲染容器和调用暂存目录。不会删除其他任务的容器。

资源原件只读挂载，工作区可写挂载；根文件系统只读，禁网，非root，2CPU/2GB，无API密钥或Docker socket。代码、参考答案和其他运行目录不挂载给处理容器。宿主负责搜集的可信协调进程仍持有API密钥，因此不要把“某处用了Docker”等同于整个系统绝对安全。

执行结束保留本次运行目录、下载、工作表、日志、预览和评分；保留镜像；不新建或删除Git仓库。你确认不需要某次运行后可以自行清理其runs目录。

## 8. 共享模板和统一交付

Agent直接读取prompts/system.md和prompts/user.md，与原生生成共用任务、字段、数据类型、缺失值和绘图要求。system.md后追加agent.md，说明目录、离线Python、文件持久性，以及先保存完整表、修图时保留数据、通过文件提交的执行方式。

用户模板仍使用同样的item_id、nlq、attributes填充。修改这两个共享文件会同时影响下一次原生生成和Agent请求。Agent实际拼接的系统说明保存在instructions.md，填充后的用户模板保存在task.txt；judge.md不会发送给生成模型。

Agent优先通过final_answer工具的answer参数提供工作区文件：

```json
{"answer":{"table_path":"work/data_table.json","code_path":"work/chart.py","log_path":"work/extraction_log.json"}}
```

工具读取三个文件，将它们组装为下面的完整对象，再交给原有校验、渲染和评估；也保留直接提交此对象的方式：

```json
{
  "viz_code": "完整Python/Altair代码",
  "data_table": [{"字段名": "实际值"}],
  "extraction_log": {"source_urls": ["实际证据URL"]}
}
```

最终保存的submission.json始终包含真实代码、行数据和来源日志。文件路径只是工具输入，不进入评估契约；仅允许读取当前运行work目录中的文件。读取后冻结内容，并保存每次尝试的三字段快照、表哈希和行数；修图后的行数减少需要在answer.row_reduction_reason中说明后重新提交。检查还报告缺少的公开attributes和null数量，但不从gold推断正确行数或任务覆盖率。Python输出若超出8000字节会标明截断，完整数据应写文件。详见[FILE_SUBMISSION.md](FILE_SUBMISSION.md)。

框架复用原有提交校验，检查JSON标量、Python语法、df使用等规则，冻结JSON副本后在Docker中试渲染。通过后同一份提交继续进入正式渲染和L1/L2/L3评分；输出submission.json可直接用--submission重评。文件方式无需模型在最后一轮输出完整表；文件大小和处理容器资源限制仍然适用，直接对象方式仍受模型输出容量限制。

## 9. 覆盖、上下文和停止机制

progress.json现在是模型可自行使用的中间文件，精简prompt不再强制要求创建。框架仍可显示已有文件和进度摘要，但不替模型读取gold补清单。在6号例子中不能把隐藏参考中的最终140行提示给模型。

每次模型请求保留原始任务、当前文件摘要与最近history_steps组完整行动/观察（配置默认12组），完整历史在磁盘。这样减少增长，但不承诺固定token窗口或绝不超上下文；大量同轮调用仍可能很长。旧细节需要回读文件，截断后记忆遗漏也是要观察的Agent能力。

正常结束必须有通过检查的三字段最终对象。smolagents用尽步骤后自动产生的兜底文字不算有效提交，也不允许额外预算外模型调用。格式或代码错误可以由模型继续修；超时/预算耗尽保留中间结果并记完成失败。模型或DeepSeek Search API服务故障导致终止记评估未完成，不当成模型零分。模型请求的网络/429/5xx额外重试次数由model_max_retries控制（默认2），DeepSeek Search API由search_max_retries控制（默认2）；两者均区分服务错误与正常空结果。

在单次请求重试之外，runner还读取run_max_retries（默认3，允许0–3）控制整次测试重试。首次运行失败后最多再试3次，总计最多4次；每次重新分配300步/1800秒生成预算，从搜集到评分重新运行。生成、提交、渲染或评分失败可重试；低分完成和启动配置错误不重试。相同执行ID下，下一次开始前删除上次所有文件，包括下载、工作区和评分，只保留最后一次；不续跑，也不把诊断反馈给模型。run.json的retry保留实际尝试次数和配置。全部失败才输出最终错误及非零退出码。原生模式和--submission维持单次行为。

在Agent完全结束后，若工作区存在可解析的data_table.json，可另存diagnostics/l1_data_only.json辅助理解搜集质量。它不进入正式总分，不反馈给Agent，也不会改变失败状态。

## 10. 网络兼容、费用和复现限制

当前机器的代理DNS将公共域名映射到198.18.0.0/15的Fake-IP。直接放宽私网检查会带来风险，因此实现只对该映射下的域名使用固定Cloudflare DoH入口验证真实公网IPv4，再连接验证地址并保留原域名TLS证书检查。直接访问私网IP、Fake-IP字面量、其他私网解析或私网重定向仍拒绝。普通公网DNS不会触发该兼容路径。公共DoH不可用时会失败，不会静默绕过检查。

费用来自多轮生成模型、DeepSeek Search API搜索及有效交付后的固定评图。Docker只消耗本机CPU/内存/磁盘。300轮不是固定金额；服务超时也不保证上游完全未计费。usage.json记录已返回的模型token，搜索保存原始响应；未返回的计费用量记为未知，不虚构credits；服务没返回的用量不能假装是0，本文不臆算账单。覆盖重试后只保留最后一次的用量，不能将其当作所有尝试的总费用。

本版没有自动断点续跑、无头浏览器、OCR、多Agent、排行榜、批量测例或跨厂商全部验证。文件保留不等于下一次命令会自动续接之前Agent。参考图结构评分对等价写法仍有原有局限，本次不借接入Agent改评分器。

## 11. 本次验证与如何自行检查

命令：

```sh
python -m unittest discover -s tests -v
BV_DOCKER_TESTS=1 python -m unittest discover -s tests -v
python -m pip check
```

测试包括实际Docker数据跨调用保留、禁网、无密钥/隐藏资料挂载、工具超时清理、父进程总超时、JSON/PDF/XLSX/HTML/CSV读取、中间文件路径检查、最终三字段对象校验、函数工具序列化、无预算外兜底调用，以及真实smolagents循环中的错误Altair参数→修正→成功提交。模型输出脚本模拟的测试不收模型费用，也不证明真实GPT会正确搜集全表。

真实6号试跑已使用GPT-5及Tavily：前两次联调分别发现SDK兼容和Fake-IP问题，修复后第三次完成12轮成功模型决策、14次Tavily搜索、9份下载和5次资源读取；第13轮模型API三次连接错误，结果为evaluation_incomplete，无正式总分，无最终表/图，也未调用L3。这证明真实工具链能运行，但不能称6号实例已完整作答或评分。

第三次记录：`runs/20261101T125630Z-979182/`。原始失败记录保留，不覆盖、不补造答案。真实小任务与最终测试结果见下一节。

## 12. 最终验收结果

全部57项测试通过（含实际Docker，0失败、0跳过）；`pip check`通过。正常退出、工具超时和父进程硬超时均已验证；检查没有残留本次Agent标签容器。

独立小任务 `runs/agent_live_smoke_20261101T131906Z/` 真实调用GPT-5、Tavily和世界银行API，在7轮决策中完成1次搜索、1次下载、2次资源读取、1次Python处理、1次显式试渲染及最终校验，成功导出离线HTML/PNG/Vega-Lite；额外正式渲染也通过。下载的原始API响应独立核对两行提交数值：CHN 1,410,710,000；USA 336,755,052，均匹配。该小任务不属于新benchmark实例、不计算正式L1/L2/L3，也没有调用评图模型。

模型返回用量：输入29,452、输出7,766 tokens；不据此编造费用。暂存目录已清理，下载原件、表、代码和图继续保留。此结果证明真实搜集到绘图交付可跑通，不证明6号全历史覆盖已解决。

结构化结果见同目录 `agent_validation.json`。


## DeepSeek Agent 接入补充

DeepSeek使用配置中的OpenAI兼容Responses前缀，读取DEEPSEEK_API_KEY；OpenAI生成读取OPENAI_API_KEY。地址、环境变量名和参数均来自providers。固定评图仍使用OpenAI，与生成端分开。

```sh
python run_bv.py --case cases/case_004/case.json --provider deepseek --model deepseek-v4-pro --mode agent
```

早期DeepSeek验收使用thinking=disabled及tool_choice=required，属于当时的实验配置。2026-11-03已移除统一关闭思考的设置，DeepSeek沿用默认推理、工具选择改为auto；OpenAI Agent改用Responses。当前配置与厂商默认档位见[THINKING.md](THINKING.md)。步数/时限仍为300步/1800秒，未重新添加单次输出上限。历史结果不会自动改为思考模式结果。

当前Agent使用真实工具调用消息和对应ID回传结果，保留reasoning_content及厂商思考签名；OpenAI Responses回传完整reasoning/function_call输出条目。不同厂商的推理强度不视为相等；真实调用验收与完整任务评分分别记录。

最近几次实际运行的停止原因见 [FAILURE_REVIEW.md](FAILURE_REVIEW.md)。运行限制现集中在agent.limits，当前80项回归测试全部通过，包含另行启用的6项真实Docker检查；本次分层重构未新增付费模型测试。

Agent提示词复用system.md/user.md，agent.md补充执行说明。2026-11-03新增优先从文件提交：工具读取文件后产出统一的viz_code/data_table/extraction_log对象，旧的直接对象输入继续兼容。历史运行日志保持原样。


## 2026-11-25：搜索后端迁移验证

当前 Agent 已移除 Tavily 依赖，统一使用 DeepSeek 独立 Search API；主模型可继续选择不同厂商。搜索读取 `agent.search_url` 和 `agent.search_api_key_env`，不注册主模型原生搜索工具。直接下载、Docker 解析/执行与三字段提交格式继续使用现有实现，无需重建 Docker 镜像。

真实工具验证返回5条搜索结果，并成功下载、读取世界银行 JSON：[工具测试报告](../../runs/deepseek_search_smoke_20261125T092759Z/report.json)。小型真实 Agent 使用 deepseek-v4-flash，5轮完成1次搜索、1次下载、1次读取、1次 Python、1次试渲染和最终验证：[Agent 测试报告](../../runs/deepseek_search_agent_smoke_20261125T092841Z/report.json)。两行2023年人口值已对照本轮下载原件，完全一致。表、代码、图、请求响应与用量均保存在该运行目录，reproduce.py 可重新执行这个小任务。它不属于正式 benchmark，不计算 L1/L2/L3，也未调用评图 API。

回归测试共173项，162项通过、11项条件测试跳过；此次真实小任务额外验证了 Docker 读取、执行和渲染。[测试日志](validation/deepseek-search-tests.log)。余额不足或HTTP 402立即停止，普通网络故障、408、429和5xx按配置重试；无效关键词返回给模型修改，正常空结果不当作服务故障。
