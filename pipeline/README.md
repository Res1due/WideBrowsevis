# WBV 任务规范挖掘

本工具从预定义领域生成待人工核验的 task spec。每轮输出 JSON 和同名 Markdown 审阅表，候选使用运行内的 `spec_NNN` 标识。[设计方案](../design/spec_mining_redesign.md)

1. **发现来源。** 公开目录提供具体表与字段元数据。Web 搜索补充网页线索。同一网站下不同资源可以保留，标题年份只作为时间线索。网页查询失败时记录异常并继续目录发现。
2. **拟定收集范围。** 从单张表、名录或同系列年度表提出记录粒度、范围和待查属性，再配适合的分析。对候选较少的领域，可启动定向目录检索或根据保存的网页线索让模型起草规范。
3. **组织首阅候选。** 同一领域先覆盖不同资源系列和收集范围，再纳入分析备选。每域预算用于限制首阅工作量。报告同时列出实际候选数、资源组数和预估宽度的可用情况。
4. **标注待核实假设。** `S` 列出候选来源，`Ω` 描述记录范围与粒度，`A` 列原始属性，`f`、`χ`、`c_p` 记录分析与图型。目录字段依据和模型假设分别标注。记录范围、字段含义及实际搜集路径由后续人工核验。

候选宽度 `w_p` 分别记录待查槽位数和计划资源数。信息量按「预估行数 × 业务列数 − 预计已给槽位」计算。复用 registry 的 `specs` 默认沿用已有元数据，缺乏行数依据时显示待核实。拟议 top-K 可以列信息量上限。完整运行或给 `specs` 加上 `--estimate-rows` 后，对入选的单个目录资源查询一次原始行数，再按草案范围计算信息量。结果保留查询依据，标识唯一性、业务过滤和属性覆盖仍要核验。一个候选可以计划使用一个资源。

## 独立网页发现

运行 `python3 pipeline/run.py registry --web-only` 跳过 Socrata，可单独查看模型生成的主题和网页检索结果。默认 `registry` 和 `run` 也会在目录检索前生成主题。复用已有 registry 时无需重新生成。

[settings.json](config/settings.json) 的 `web_search.languages` 控制语言，默认是中文、英文、日文和西班牙文。每轮先用配置的模型一次性为每个领域和每种语言提出一条本地化查询。提示要求选择不同机构、地区和可复核的历史数据系列。10 个领域和 4 种语言会触发一次主题生成和 40 次独立网页搜索，混合模式另有目录派生搜索。配置的模型和网页搜索均需要相应的 API 环境变量。

registry 的 `topic_model` 和 `web_queries[领域][语言]` 保存模型名与实际检索词。检索结果用原词查找，同一查询按主机去重。设置 `web_search.enabled` 为 false 可关闭网页生成与搜索。主题生成失败时，混合模式在 `web_errors` 记录原因并继续目录发现，纯网页模式直接报错。单次搜索失败时保留其余查询的结果。

registry 的 `websites` 保存网站线索，检索词只表示来源方向，需再核对机构、原始报表和统计期。仅网页运行的 metadata 中 `sources` 为空，网页候选可使用 `webspecs --registry` 另行起草。普通目录挖掘只读取具有字段元数据的资源。

## 从网站线索起草可搜集的 spec

`run`、`specs --web-drafts` 和 `webspecs --registry` 默认尝试读取网页和每页至多两个表格或 PDF 附件。每份限 6 MiB，PDF 通过 Poppler 的 `pdftotext` 读取前三页，XLSX 预览首张工作表。只保存摘要和地址到结果的 `web_previews`。按领域把公开摘录交给配置的模型，未读到正文的线索单独按标题起草。多领域时还按原检索语言寻找跨主机互补资料。开启 `web_search.explore_joins` 时还会按检索语言用标题尝试跨站组合，连接字段需人工核对。每类请求最多三个领域或语言并发，调用量取决于可读性与语言数。若只希望用标题起草，可关闭 `web_search.preview_documents`。使用将公网域名解析到 198.18.0.0/15 的本地代理时，可对本次命令设置 `WBV_FAKE_DNS=1`。

选题阶段看入口、实体范围、原始字段和分析思路。可读预览标记为 `document_preview`，只有标题线索标记为 `discovery_lead_only`。缺少原文或估算值仍可进入审阅。模型未提出可用方向、来源编号不匹配等情况记在 `screened_out`。正式建例时再核实。

- `w_p.information` 用拟议维度数量的乘积估算行数，再乘以字段数并扣除给定槽位。维度和依据见 `axes`。该估算假设组合齐全。页面原始行数可能包括标题、汇总和布局行，不直接作为候选行数。
- `w_p.source_breadth` 统计被提案引用且有预览的计划文档。对同路径的常见格式和分页去重，目录与附件同时列入时暂不计数。跨站转载、同库镜像和目录下尚未展开的年报仍待核实。无法估算时留空。
- `summary.review_queue` 最多列出 30 条优先审阅候选。排序时优先照顾较少出现的分析类别、领域和主机，再考虑来源重叠、预计信息量和跨主机连接。分析类别沿用模型提案，其他候选仍可查阅。跨主机不保证发布机构不同。

## 领域标注与覆盖

[domains.json](config/domains.json) 只保存规范名称。来源线索可以有多个领域。每个正式实例按题面要回答的主要问题确定一个主领域，主图指标优先于发布机构、辅助字段或网站名称。

| 领域 | 分界依据 |
|---|---|
| Transportation | 出行、运输网络、客货运服务及运营表现 |
| Energy & Resources | 发电、用电、电价、燃料、能源效率和资源回收利用 |
| Education | 招生、师资、教学、学业与学校表现，包括语言考试和体育课 |
| Economy & Finance | 经济发展、企业、贸易、收入、银行与金融 |
| Sports | 赛事、运动员、球队、体育设施与运动参与 |
| Arts & Culture | 文艺作品、文化遗产、博物馆与图书馆等文化机构 |
| Earth & Environment | 地球观测、气候、灾害、污染排放、生态与自然保护区 |
| Government & Public Policy | 治理、法律、选举、公共财政、行政措施和市政服务评估 |
| Health & Medicine | 健康结果、医疗服务、公共卫生、疾病与食品安全 |
| Science & Technology | 科研成果、科学奖项、技术发展与天文观测 |

审核时按资源逐条检查。已核实且与题意一致的垂类资源可沿用其领域。综合门户、跨来源任务和历史实例按实际分析内容确认。整词匹配只能减少子串误报，例如 `agriculture` 误中 `culture`。遇到 `language arts` 或 `food safety culture` 仍须复核语义。

- 目录表的挖掘读取 `result/metadata/<run_id>.json` 中的 `sources[].domains`。审核本轮资源时可更正其标签，移除无关标签，空列表表示不参与目录挖掘。标签须在该轮 `domains` 中存在。
- 网页线索按 `result/registry/<run_id>.json` 的 `websites[领域][子主题]` 分组。移除或移动网页链接只影响网页线索。复用旧批次时，`--domain` 使用该轮原名，保留历史发现记录。
- 题面定稿后在隐藏的 `gold/policy.json` 写入 `"domain": {"primary": "Government & Public Policy", "secondary": ["Earth & Environment"]}`。没有独立次主题时填空数组。公开 `case.json` 不加标签。保护区访问与关注度归地球与环境，市政公园政策调查归政府与公共政策。

选题前和验收后运行 `python3 pipeline/domain_coverage.py`，从当前实例生成 Markdown 交叉表。每例只按主领域和主分析类别计一次。优先考虑样本少的领域与空缺组合，不设总例数或逐格配额。检索深度和介质描述参考路线，不限制模型寻找等价来源。

## 运行

完整运行默认发现来源、按需补搜目录、挖掘网页与目录候选、估算目录行数，再扩写实例草案。按配置预览网页并探索跨站组合。`run` 可用 `--registry-only` 或 `--specs-only` 提前结束，挖掘时可指定 `--domain` 和 `--per-domain`。以下四个阶段开关仅用于复用已有 registry 的 `specs`，以保留离线挖掘能力。

在仓库根目录执行。领域、来源和模型配置见 [domains.json](config/domains.json) 与 [settings.json](config/settings.json)。

```sh
# 完整运行，省略 run 效果相同。包含联网搜索和模型 API 调用
python3 pipeline/run.py run

# 只生成网站索引和资源元数据，等同于 python3 pipeline/run.py registry
# 仍会生成多语言检索词并联网检索，保存后跳过任务挖掘、行数估算和扩写
python3 pipeline/run.py run --registry-only

# 从头搜集并估算广度，保存 specs 的 JSON 和 Markdown 后停止。仍会调用搜索和模型服务
python3 pipeline/run.py run --specs-only

# 用已保存的 registry 挖掘 spec
python3 pipeline/run.py specs pipeline/result/registry/<run_id>.json

# 三领域小测试，每域预算 6 条，定向补搜并估算入选目录资源的规模
python3 pipeline/run.py specs pipeline/result/registry/<run_id>.json \
  --domain 'Energy & Resources' --domain Sports --domain 'Arts & Culture' \
  --per-domain 6 --supplement --estimate-rows

# 使用已保存的网页线索起草候选，混合目录时共同分配每域预算
python3 pipeline/run.py specs pipeline/result/registry/<run_id>.json --web-drafts

# 对所选候选做单独检查，输出写入 result/checks
python3 pipeline/check_candidate.py pipeline/result/specs/<run_id>.json spec_001

# 运行按连续年度系列核查范围和宽度的既有流程
python3 pipeline/run.py specs pipeline/result/registry/<run_id>.json --check-width

# 独立起草网页草案，或离线整理历史草案
python3 pipeline/run.py webspecs --registry pipeline/result/registry/<run_id>.json
python3 pipeline/run.py webspecs --from-drafts pipeline/result/web_specs/<old_run_id>.json

python3 -m unittest discover -s pipeline
```

`--supplement` 对拟议范围少于预算的领域启用目录查询，按领域复用本轮最多三个英文目录子主题，排除模型生成的整句网页查询，无适用子主题时使用领域名称。目录补搜与行数估算使用公开 Socrata 接口。网页搜索和模型起草使用配置的 API 及环境变量。定向新增资源所生成的规范保存在本次候选结果，检索记录附在结果末尾。

## 扩写为候选实例

`run` 默认扩写。复用 registry 时给 `specs` 加上 `--expand` 可在保存 spec 后调用模型生成候选实例。也可以对已保存的 spec 运行单独扩写。模型在同一次请求中查看整轮 spec，自行兼顾单条深化与跨资源组合，根据线索质量决定生成多少候选。

```sh
python3 pipeline/run.py specs pipeline/result/registry/<run_id>.json --expand
python3 pipeline/run.py expand pipeline/result/specs/<run_id>.json
```

输出为 `result/instance_drafts/` 中同名的 JSON 和 Markdown，以原 spec 的运行 ID 和引用 ID 回溯来源。程序检查来源链接、去除重复草案，并按「预计纳入行数 × 属性列数 − 已给槽位」复算信息量。预估少于 1200 的草案和模型请求异常记录在同一份文件。所有留存实例草案待人工复核。扩写使用配置中的模型 API。[扩写 prompt](expand_spec_prompt.md)

候选核验在 `result/instance_drafts/refinement_*.md` 记录：深度核验选定草案的来源、字段、行数与连接键并修正宽度，同时把否决原因写入对应 JSON 的 `review_status` 与 `refinement`；未核验草案保持 pending。[最新核验报告](result/instance_drafts/refinement_20261208T0355.md)

## 追溯一次完整运行

[最新候选报告](result/instance_drafts/20261208T025453035269Z.md) 中的 `draft_011` 可以沿三个运行文件追溯。政府与公共政策是预设领域。发现阶段登记了德州地方政府债务报告的多份年度资源。挖掘阶段分别从 FY2016、FY2018、FY2021 提出单资源的申报记录构成分析，对应 [spec_036、spec_039、spec_040](result/specs/20261207T141749780610Z.md)。扩写时，模型在同一请求中看到这轮的全部 40 条 spec，并将上述三条组合为按财年比较机构类型构成的候选。拟议记录键是财政年度与申请 ID，三个年度资源分别提供各自的记录。

模型估计三份资源合计 5,864 条原始记录，过滤和去重后暂按 5,500 行。候选文件报告 16,500 个槽位，因为模型把三列都算作待查。若财政年度随各批记录给定，按 WBV 口径应扣除 5,500 个已给槽位，得到 11,000 个待查槽位。实际有效行数、键唯一性和机构类型是否可比都留待复核。这个例子说明程序的算术复算依赖草案正确声明已给信息。

查阅 JSON 时，用候选文件的 `specs_run_id` 找对应 spec 文件，用单条候选的 `spec_ids` 找输入规范，再通过该 spec 文件的 `registry_run_id` 关联 [网站 registry](result/registry/20261207T132144589746Z.json) 和同名的 [结构化元数据](result/metadata/20261207T132144589746Z.json)。定向补搜得到的后续来源登记在本次 spec 文件的补搜记录和候选来源字段中。

## 时间范围控制

数据时间上限为 **2024 年 12 月 31 日**（`mining.last_year`，当前配置 2024）。来源发现、任务规范挖掘、候选生成和人工验收执行同一规则：观测数据、事件发生时间、统计年度、实体筛选依据、排名、分类、成员名单、资格认证、获奖记录及影响取值的参数更新时间均不得晚于截止日；报告发布日期、网页访问日期和快照保存日期不受限制。允许使用之后发布、下载或冻结的历史资料，但必须确保其实际描述的数据符合时间限制。

- `discover.py` 的主题提示词读取 `mining.last_year`，并保留对包含多年历史记录的持续更新数据库的发现能力。
- `web_spec.py` 的系统提示词、`proposal_errors()` 和网页候选、组合候选、修复候选共用同一截止时间；明确超出截止日的目标数据被拒绝，无法确定覆盖范围的候选追加待核验说明。
- `candidates.py` 对单资源候选识别时间字段并写入 `time_end`，行数估算按该字段筛选后的有效范围执行；标题明确指向截止日之后年度的单年度资源不进入候选。
- `expand.py` 校验候选 `scope` 的期次、实体范围和纳入规则；超出截止日拒绝，无法判断时保留为待人工核验候选。`expand_spec_prompt.md` 使用 `{{LAST_YEAR}}` 传入同一配置。
- `check_candidate.py` 复核时间范围，并按时间筛选条件统计或排序目标记录。

回归测试见 `test_time_scope.py`，覆盖历史年度范围、之后发布的年度报告、学年记录、未来名录或认证改变历史样本、动态数据库筛选与无法确定时间等场景。
