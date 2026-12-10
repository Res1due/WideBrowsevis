# WBV 候选核验报告（2026-12-09，第五轮）

重跑候选发现：registry `20261209T114057884527Z.json` → specs `20261209T114059707804Z.json`（48 条）。LLM 扩写仍因无 DEEPSEEK_API_KEY 未运行。

## 环境阻塞（如实记录）

本批 registry/specs 全部指向 Socrata 门户（data.cityofnewyork.us、data.edmonton.ca、data.cdc.gov、data.bts.gov、bythenumbers.sco.ca.gov 等）。运行环境对这些主机的全部请求返回 **HTTP 403**（IP 限流；浏览器 UA、catalog API、CSV 导出、web_fetch 均无效）。因此：

- 候选**设计**（构成、逐年趋势、双变量关联、分布、区域排名、部门构成）保留并用于 10 个新实例；
- 候选**数据源**无法采集，答案来源改用可访问的同类官方统计接口；
- 逐例映射写入 `design_inspiration.json`（registry_candidates + source_substitution 字段）与 `retrieval_routes.json`（candidate_source 字段）；
- 未宣称候选数据源已采集，Socrata 候选保留待环境恢复后补采。

## 新增实例（case_038–047）

| 实例 | 主类别 | 参考来源 | W_info | 设计参考 |
| --- | --- | --- | ---: | --- |
| case_038 | comparison | WHO GHO | 1480 | WideSearch ws_en_063/050 |
| case_039 | trend | World Bank | 2400 | WideSearch ws_en_098/zh_097 |
| case_040 | correlation | WHO GHO | 1480 | WideSearch ws_en_063/048 |
| case_041 | distribution | NOAA NCEI | 2190 | WideSearch ws_en_065/zh_017 |
| case_042 | composition | Eurostat | 1620 | registry spec_001/043（替代来源） |
| case_043 | trend | Eurostat | 1348 | registry spec_001/004（替代来源） |
| case_044 | correlation | Eurostat | 2588 | registry spec_009/011（替代来源） |
| case_045 | distribution | World Bank | 2400 | registry spec_006/010（替代来源） |
| case_046 | ranking | Eurostat | 1700 | registry spec_001/004（替代来源） |
| case_047 | composition | World Bank | 2880 | registry spec_005/009（替代来源） |

## 数据源与主题多样性说明

- 发布体系：WHO GHO ×2、World Bank ×3、Eurostat ×4、NOAA NCEI ×1。WHO/World Bank 与既有 case_002 同源体系，已在各例 balance_audit/policy 注明；本批因 Socrata 阻塞导致单一体系集中度偏高，如实记录。
- 图族：哑铃、多线、散点、山脊线（新）、100% 堆叠、排名条形；未新增交互控件类型（均固定视图+悬停）。

## 已否决/不可用

| 来源 | 原因 |
| --- | --- |
| Socrata 全部门户（NYC/Edmonton/CDC/BTS/CA SCO/Chicago/Montgomery...） | HTTP 403 IP 限流，本轮不可采集 |
| UNESCO WHC | 403（XML 与 HTML 均被拦） |
| TfNSW open data | 403 |
| ONS/gov.uk UK HPI | 429/无稳定 CSV 资产链接 |
| IPU / Census / BLS / NCES | 网络策略拦截 |
| data.chhs.ca.gov | DNS 失败 |
