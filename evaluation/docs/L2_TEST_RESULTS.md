# L2 测试结果汇总

依据仓库中已保存的运行记录整理，未重新调用模型或修改历史评分。所有分数均为百分制；“—”表示仅要求普通悬停，动态交互维度不适用。

## 统计口径

- 共31份已完成的运行证据式L2评分：6次真实模型生成、14次Gold提交评测（含一次L1/L3全链路）、11次受控验证。
- “三项改进后”共5次：加入数字字符串／日期摘要、提交代码与派生表样本、需求／公共规则引用约束。其余26次缺少部分上述证据，不能当作完全相同条件的结果。
- 评审模型均为gpt-6-luna。旧机械结构评分与未完成评测不计入本表。
- 运行ID中的时间为UTC。所有31份报告均为complete，但不表示全部单元格或浏览器交互已验证。

## 结果表

| 测试条件 | 测试对象 | 结构 | 数据表达 | 交互 | L2总分 | 主要结果／边界 | 评分原文件 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 三项改进后 | GPT-5.5｜02 经济体 | 88.00 | 83.00 | 65.00 | 80.90 | 比例样本正确；人口面积映射有偏差；点击详情与缺坐标者访问未充分验证。 | [20261126T145325Z-167344](/Users/resii/Desktop/widebrowse-vis/runs/20261126T145325Z-167344/l2_report.json) |
| 三项改进后 | GPT-5.5｜04 布克奖，第一次 | 98.00 | 94.00 | 82.00 | 92.80 | 缺失月份计数等样本一致；年份与阶段联动有证据；真实浏览器事件未验证。 | [20261127T015613Z-f089a7](/Users/resii/Desktop/widebrowse-vis/runs/20261127T015613Z-f089a7/l2_report.json) |
| 三项改进后 | GPT-5.5｜04 布克奖，第二次 | 96.00 | 78.00 | 84.00 | 84.60 | 聚合基本一致；明细文字为NA、tooltip为null，缺失显示不统一；Winner分支未测试。 | [20261127T020050Z-e4608f](/Users/resii/Desktop/widebrowse-vis/runs/20261127T020050Z-e4608f/l2_report.json) |
| 三项改进后／受控 | 地震矩正确公式 | 100.00 | 88.00 | — | 92.50 | 样本73.9548、56.0533与公式一致；输入分量单位标注不充分，未穷尽全部记录。 | [l2_formula_check_20261126T150012Z/correct](/Users/resii/Desktop/widebrowse-vis/runs/l2_formula_check_20261126T150012Z/correct/l2_report.json) |
| 三项改进后／受控 | 地震矩错误公式 | 98.00 | 35.00 | — | 58.63 | 识别出非对角项平方漏乘2：预期73.95，实际52.8514；结构仍基本正确。 | [l2_formula_check_20261126T150012Z/wrong_off_diagonal_weight](/Users/resii/Desktop/widebrowse-vis/runs/l2_formula_check_20261126T150012Z/wrong_off_diagonal_weight/l2_report.json) |
| 此前的运行证据方案 | GPT-5.5｜09 地震矩 | 78.00 | 57.00 | — | 64.88 | 计数样本一致；公式证据不足，未明确定位实际公式错误；对中间字段要求有误罚倾向。 | [20261126T134500Z-429839](/Users/resii/Desktop/widebrowse-vis/runs/20261126T134500Z-429839/l2_report.json) |
| 此前的运行证据方案 | DeepSeek Flash｜09 地震矩 | 96.00 | 72.00 | — | 81.00 | 371行、25年计数吻合；年度矩总和证据不足；存在非零基线偏好带来的扣分风险。 | [20261126T135703Z-0e48cc](/Users/resii/Desktop/widebrowse-vis/runs/20261126T135703Z-0e48cc/l2_report.json) |
| 此前的运行证据方案 | DeepSeek Flash｜09 地震矩，再次生成 | 10.00 | 5.00 | — | 6.88 | 86行的六个张量分量全部缺失，只画出事件数，缺少要求的标量矩总和。 | [20261126T142936Z-7743c9](/Users/resii/Desktop/widebrowse-vis/runs/20261126T142936Z-7743c9/l2_report.json) |
| 此前／Gold全链路 | 02 经济体，Gold表＋Gold代码 | 86.00 | 82.00 | 48.00 | 76.40 | 不是DeepSeek新生成；L1/L3均100；缺坐标经济体详情和点击访问证据不足。 | [20261126T132901Z-675e48](/Users/resii/Desktop/widebrowse-vis/runs/20261126T132901Z-675e48/l2_report.json) |
| 此前／Gold单独评测 | 01 奥斯卡 | 94.00 | 82.00 | 78.00 | 84.80 | 分面、参考线、比例样本符合；完整分组计数与真实点击未充分验证。 | [l2_validation_20261126T130216Z/case_001](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_001/l2_report.json) |
| 此前／Gold单独评测 | 02 经济体 | 74.00 | 76.00 | 56.00 | 71.40 | 美国GDP份额样本正确；第二组对齐、缺失提示及无坐标实体详情不足。 | [l2_validation_20261126T130216Z/case_002](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_002/l2_report.json) |
| 此前／Gold单独评测 | 03 大学招生 | 98.00 | 86.00 | — | 90.50 | Caltech样本的录取率与入学率正确；其余学校记录未充分对齐。 | [l2_validation_20261126T130216Z/case_003](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_003/l2_report.json) |
| 此前／Gold单独评测 | 04 布克奖 | 96.00 | 72.00 | 82.00 | 81.20 | 年份总数、部分联动吻合；月份／出版社细分未完全核验，扰动差异原因未明。 | [l2_validation_20261126T130216Z/case_004](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_004/l2_report.json) |
| 此前／Gold单独评测 | 05 NCAA排球名单 | 94.00 | 82.00 | 20.00 | 73.20 | 名单数量样本吻合；学校选择联动证据不足，四分位数／完整分箱未核验。 | [l2_validation_20261126T130216Z/case_005](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_005/l2_report.json) |
| 此前／Gold单独评测 | 06 大学教职工 | 95.00 | 86.00 | 60.00 | 83.50 | 性别数量与总量样本吻合；排序、筛选前处理及真实操作未充分验证。 | [l2_validation_20261126T130216Z/case_006](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_006/l2_report.json) |
| 此前／Gold单独评测 | 07 众议院投票 | 98.00 | 93.00 | 82.00 | 92.30 | 党派分母与份额样本正确，范围／排序变化有证据；真实UI未验证。 | [l2_validation_20261126T130216Z/case_007](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_007/l2_report.json) |
| 此前／Gold单独评测 | 08 大西洋气旋 | 92.00 | 91.00 | 82.00 | 89.50 | 季节计数和部分风速统计吻合；同风速ID排序、部分单条对齐未验证。 | [l2_validation_20261126T130216Z/case_008](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_008/l2_report.json) |
| 此前／Gold单独评测 | 09 地震矩 | 98.00 | 60.00 | — | 74.25 | 25年、371次事件总数吻合；年度公式缺少完整证据，扰动差异未解释。 | [l2_validation_20261126T130216Z/case_009](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_009/l2_report.json) |
| 此前／Gold单独评测 | 10 NBA总决赛 | 98.00 | 95.00 | — | 96.13 | 两分／罚球得分及份额样本正确，堆叠总量一致；非穷尽核验。 | [l2_validation_20261126T130216Z/case_010](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_010/l2_report.json) |
| 此前／Gold单独评测 | 11 大都会藏品年代 | 90.00 | 65.00 | — | 74.38 | 合计250件吻合；从0起完整分箱、两组分箱对齐及成员列表未充分验证。 | [l2_validation_20261126T130216Z/case_011](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_011/l2_report.json) |
| 此前／Gold单独评测 | 12 电动车能耗 | 96.00 | 83.00 | — | 87.87 | 样本落箱与176条总计一致；第二组及全部成员计数未充分验证。 | [l2_validation_20261126T130216Z/case_012](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_012/l2_report.json) |
| 此前／Gold单独评测 | 13 极地海冰 | 100.00 | 97.00 | — | 98.13 | 样本年均值、极差及不完整年处理吻合；真实悬停未验证。 | [l2_validation_20261126T130216Z/case_013](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/case_013/l2_report.json) |
| 此前／受控验证 | 正确比率图 | 100.00 | 97.00 | — | 98.13 | 正确样本：A为60%、H为80%；排除未知值。 | [l2_validation_20261126T130216Z/correct](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/correct/l2_report.json) |
| 此前／受控验证 | 等价交换坐标轴 | 100.00 | 100.00 | — | 100.00 | 接受等价横向条形图，未因轴方向不同扣分。 | [l2_validation_20261126T130216Z/equivalent_swapped_axes](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/equivalent_swapped_axes/l2_report.json) |
| 此前／受控验证 | 合法Top-K | 98.00 | 96.00 | — | 96.75 | 接受只显示前两名；未将合法筛选误判为漏数据。 | [l2_validation_20261126T130216Z/legitimate_top_k](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/legitimate_top_k/l2_report.json) |
| 此前／受控验证 | 正常筛选控件 | 100.00 | 96.00 | 80.00 | 94.00 | 阈值0.5剩3项，阈值1剩0项；真实UI未验证。 | [l2_validation_20261126T130216Z/working_control](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/working_control/l2_report.json) |
| 此前／受控验证 | 错误分母 | 98.00 | 30.00 | — | 55.50 | A应60%却显示6%，H应80%却显示8%；识别十倍偏差。 | [l2_validation_20261126T130216Z/wrong_denominator](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/wrong_denominator/l2_report.json) |
| 此前／受控验证 | 缺失值填零 | 95.00 | 58.00 | — | 71.88 | 对象数与有效值统计提示未知值被当零；证据未直接覆盖该对象。 | [l2_validation_20261126T130216Z/null_to_zero](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/null_to_zero/l2_report.json) |
| 此前／受控验证 | 标签与数值错配 | 98.00 | 45.00 | — | 64.88 | 识别A、H等部门与比率错配。 | [l2_validation_20261126T130216Z/wrong_labels](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/wrong_labels/l2_report.json) |
| 此前／受控验证 | 有控件但无效果 | 95.00 | 90.00 | 0.00 | 73.50 | 注入阈值无场景变化，交互得0分。 | [l2_validation_20261126T130216Z/dead_control](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/dead_control/l2_report.json) |
| 此前／受控验证 | 缺少要求的控件 | 98.00 | 94.00 | 0.00 | 76.40 | 缺少明确要求的筛选交互，交互得0分。 | [l2_validation_20261126T130216Z/missing_control](/Users/resii/Desktop/widebrowse-vis/runs/l2_validation_20261126T130216Z/missing_control/l2_report.json) |

## 如何解读

- 13个Gold单独评测全部完成，平均L2为84.40。这是兼容性与评审诊断，不是生成模型成绩；Gold没有统一满分，反映证据不足、参考实现与query可能有差异及评审保守性等问题。
- 三项改进后的公式对照：相同371条输入，正确公式92.50，错误公式58.63，相差33.88分；错误主要体现在数据表达维度（88降至35）。这只能证明该受控实验能区分该错误。
- 两次布克奖是两份不同提交：92.80与84.60不能当作同一提交重复评审的波动。
- 对交互的测试主要是Vega信号／选择状态注入，没有真实浏览器DOM操作；部分控件分支未被抽中。
- 评分JSON检查只验证分数范围、证据路径与需求引文存在，不证明推理必然正确；此前结果含证据不足导致的保守扣分与偏好性扣分。
- 不将模型生成、Gold和受控样例合并计算一个平均成绩。

## 工程验证记录

最近保存的验证记录：145项单元测试（跳过10项）、17项Docker证据套件测试，覆盖13个参考图表探针。该记录不是本轮重新执行的测试。

[证据改进验证记录](/Users/resii/Desktop/widebrowse-vis/evaluation/docs/validation/l2_evidence_checks.json)
[13个Gold与9个受控样例验证记录](/Users/resii/Desktop/widebrowse-vis/evaluation/docs/validation/l2_validation.json)
