# WBV 候选核验报告（2026-12-09，第四轮）

重跑候选发现：新 registry `20261209T045817646933Z.json` → specs `20261209T045839237714Z.json`（48 条）。LLM 扩写因环境无 DEEPSEEK_API_KEY 未运行，选题依据 specs 与 WideSearch 例题扩展。

## 已选入构建

| 来源 | 实例 | 修正宽度 | 说明 |
| --- | --- | --- | --- |
| Austin 创意空间名录（spec 检索） | case_033 | 679×6=4074 | camp_id 主键；2016 静态名录；分面环形图 |
| Montgomery FY2013 参与指标（spec 检索） | case_034 | 202×7=1414 | 出勤率×流动率；cluster 'N/A'→null |
| spec_042（MTA 地铁站环境调查） | case_035 | 240×5=1200 | 与 029 同家族不同数据集 |
| spec_001（CA SCO 支出，历史窗口） | case_036 | 522×4−522=1566 | 派生求和；:updated_at 规则 |
| Chicago 进度报告卡（spec 检索） | case_037 | 566×8=4528 | ES/HS/MS 对照；safety/env 部分 null |

## 已否决/弃用

| 来源 | 原因 |
| --- | --- |
| NYC 水消费（ia2d-e54m） | 仅年度全市汇总（~46 行），无月度分区分组 |
| WHO GHO 性别寿命 | WHOSIS_000001 无 SEX_FML 序列 |
| ONS/gov.uk 英国房价 | 429/无稳定 CSV 资产链接 |
| IPU / BLS / NCES / Census API | 网络策略拦截 |
| Michigan 各源 | 门户已迁移至 ArcGIS（失效） |
| draft_012（SSE）、Austin 建筑许可 | 自由文本不可裁决 / 活名录 |
