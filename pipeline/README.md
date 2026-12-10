# WBV 任务规范挖掘

本工具从预定义领域生成待人工核验的 task spec。每轮输出 JSON 和同名 Markdown 审阅表，候选使用运行内的 `spec_NNN` 标识。[设计方案](../design/spec_mining_redesign.md)

1. **发现来源。** 公开目录提供具体表与字段元数据。Web 搜索补充网页线索。同一网站下不同资源可以保留，标题年份只作为时间线索。网页查询失败时记录异常并继续目录发现。
2. **拟定收集范围。** 从单张表、名录或同系列年度表提出记录粒度、范围和待查属性，再配适合的分析。对候选较少的领域，可启动定向目录检索或根据保存的网页线索让模型起草规范。
3. **组织首阅候选。** 同一领域先覆盖不同资源系列和收集范围，再纳入分析备选。每域预算用于限制首阅工作量。报告同时列出实际候选数、资源组数和预估宽度的可用情况。
4. **标注待核实假设。** `S` 列出候选来源，`Ω` 描述记录范围与粒度，`A` 列原始属性，`f`、`χ`、`c_p` 记录分析与图型。目录字段依据和模型假设分别标注。记录范围、字段含义及实际搜集路径由后续人工核验。

候选宽度 `w_p` 分别记录待查槽位数和计划资源数。信息量按「预估行数 × 业务列数 − 预计已给槽位」计算。默认沿用已有元数据，缺乏行数依据时显示待核实。拟议 top-K 可以列信息量上限。启用 `--estimate-rows` 后，对入选的单个目录资源查询一次原始行数，再按草案范围计算信息量。结果保留查询依据，标识唯一性、业务过滤和属性覆盖仍要核验。一个候选可以计划使用一个资源。

## 运行

在仓库根目录执行。领域、来源和模型配置见 [domains.json](config/domains.json) 与 [settings.json](config/settings.json)。

```sh
# 从预设领域发现来源并挖掘草案
python3 pipeline/run.py

# 只生成网站索引和资源元数据
python3 pipeline/run.py registry

# 用已保存的 registry 生成草案
python3 pipeline/run.py specs pipeline/result/registry/<run_id>.json

# 三领域小测试，每域预算 6 条，定向补搜并估算入选目录资源的规模
python3 pipeline/run.py specs pipeline/result/registry/<run_id>.json \
  --domain 'Energy & Environment' --domain Sports --domain 'Arts & Culture' \
  --per-domain 6 --supplement --estimate-rows

# 候选范围不足时，可加 --web-drafts 使用已保存的网页线索调用模型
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

`--supplement` 对拟议范围少于预算的领域启用目录查询，可在 `supplement_queries` 配置领域检索词。未配置的领域使用其名称。目录补搜与行数估算使用公开 Socrata 接口。网页搜索和模型起草使用配置的 API 及环境变量。定向新增资源所生成的规范保存在本次候选结果，检索记录附在结果末尾。

## 扩写为候选实例

加上 `--expand` 可在保存 spec 后调用模型生成候选实例。也可以对已保存的 spec 运行单独扩写。模型在同一次请求中查看整轮 spec，自行兼顾单条深化与跨资源组合，根据线索质量决定生成多少候选。

```sh
python3 pipeline/run.py specs pipeline/result/registry/<run_id>.json --expand
python3 pipeline/run.py run --supplement --expand
python3 pipeline/run.py expand pipeline/result/specs/<run_id>.json
```

输出为 `result/instance_drafts/` 中同名的 JSON 和 Markdown，以原 spec 的运行 ID 和引用 ID 回溯来源。程序检查来源链接、去除重复草案，并按「预计纳入行数 × 属性列数 − 已给槽位」复算信息量。预估少于 1200 的草案和模型请求异常记录在同一份文件。所有留存实例草案待人工复核。扩写使用配置中的模型 API。[扩写 prompt](expand_spec_prompt.md)

候选核验在 `result/instance_drafts/refinement_*.md` 记录：深度核验选定草案的来源、字段、行数与连接键并修正宽度，同时把否决原因写入对应 JSON 的 `review_status` 与 `refinement`；未核验草案保持 pending。[最新核验报告](result/instance_drafts/refinement_20261208T0355.md)

## 追溯一次完整运行

[最新候选报告](result/instance_drafts/20261208T025453035269Z.md) 中的 `draft_011` 可以沿三个运行文件追溯。政府与公共政策是预设领域。发现阶段登记了德州地方政府债务报告的多份年度资源。挖掘阶段分别从 FY2016、FY2018、FY2021 提出单资源的申报记录构成分析，对应 [spec_036、spec_039、spec_040](result/specs/20261207T141749780610Z.md)。扩写时，模型在同一请求中看到这轮的全部 40 条 spec，并将上述三条组合为按财年比较机构类型构成的候选。拟议记录键是财政年度与申请 ID，三个年度资源分别提供各自的记录。

模型估计三份资源合计 5,864 条原始记录，过滤和去重后暂按 5,500 行。候选文件报告 16,500 个槽位，因为模型把三列都算作待查。若财政年度随各批记录给定，按 WBV 口径应扣除 5,500 个已给槽位，得到 11,000 个待查槽位。实际有效行数、键唯一性和机构类型是否可比都留待复核。这个例子说明程序的算术复算依赖草案正确声明已给信息。

查阅 JSON 时，用候选文件的 `specs_run_id` 找对应 spec 文件，用单条候选的 `spec_ids` 找输入规范，再通过该 spec 文件的 `registry_run_id` 关联 [网站 registry](result/registry/20261207T132144589746Z.json) 和同名的 [结构化元数据](result/metadata/20261207T132144589746Z.json)。定向补搜得到的后续来源登记在本次 spec 文件的补搜记录和候选来源字段中。

时间口径：数据实际覆盖期最晚到 2025 年 12 月 31 日，优先采用 2024 年及以前的记录。年度挖掘上限由配置中的 `mining.last_year` 指定。
