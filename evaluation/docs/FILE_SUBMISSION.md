# Agent从文件提交完整数据

2026-11-03：Agent优先将处理好的数据写入文件，再由final_answer读取并交付。模型不用在最后一轮重新输出几百行JSON。运行命令、厂商配置、原生生成和L1/L2/L3评分方法不变。

## 操作流程

1. Agent调用run_python，在禁网Docker中处理下载文件，将完整表保存为`/work/data_table.json`。该文件是行对象组成的JSON数组，包含公开attributes中的全部字段。
2. 将使用注入df、最终赋值chart的代码保存为`/work/chart.py`，将包含source_urls的对象保存为`/work/extraction_log.json`。
3. 可以用render_chart试绘；修图时编辑代码并保留完整表。每次Python容器的变量独立，work文件跨调用保留。
4. Agent结束时调用：

```json
{
  "answer": {
    "table_path": "work/data_table.json",
    "code_path": "work/chart.py",
    "log_path": "work/extraction_log.json"
  }
}
```

工具仅读取本次运行work中的文件，不接受绝对路径、目录、越界路径或指向外部的链接；单文件仍限制为64MB。工具将文件内容冻结为原有对象：

```json
{
  "viz_code": "实际代码",
  "data_table": [{"字段": "实际值"}],
  "extraction_log": {"source_urls": []}
}
```

之后仍需通过原有格式校验和禁网Docker渲染。最终submission.json包含真实数据，不包含table_path等传输字段。直接将上面的三字段对象传入answer也仍然支持；文件形式与直接对象不能混用。

Python工具的stdout最多展示8000字节。超过时返回stdout_truncated=true、stdout_bytes_total和提示，完整日志仍保留；截断不影响写入work的文件。不要用打印整张表再让模型抄写作为交付渠道。

## 检查与修正

工具记录行数、表内容SHA-256、原始文件SHA-256、缺少的公开字段及null数量。缺少任何已声明字段的行会被拒绝；null保留，不擅自填值。工具观察中仅显示诊断摘要；完整表仍在提交对象及磁盘快照中，即使渲染失败也无需把整表再次传给模型。

如果新提交比上一次通过格式和字段检查的提交少行，会要求恢复数据，或在answer中增加解释后重新提交：

```json
{
  "answer": {
    "table_path": "work/data_table.json",
    "code_path": "work/chart.py",
    "log_path": "work/extraction_log.json",
    "row_reduction_reason": "修正了错误的年份范围，删除范围外条目。"
  }
}
```

解释仅作确认和审计，会从最终三字段对象中移除；它不是正确性证明。程序不根据gold给模型反馈正确行数，不自动解析query的年份或实体范围，也不能阻止第一次就提交残缺表，或行数不变但内容错误。Agent仍须自查公开query，评分仍由原有评估器执行。

## 查看文件和代码

| 位置 | 内容 |
| --- | --- |
| `runs/<执行ID>/agent/work/` | 模型保存的完整表、代码和来源日志 |
| `agent/submissions/0001.json`等 | 每次完成契约解析的提交快照，包括随后字段检查或渲染未通过的尝试 |
| `agent/events.jsonl`的submission_check | 每次尝试的行数、文件路径、哈希、缺失字段、null数和删减解释 |
| `agent/model_*_request.json` | 可检查最终工具参数是否只含文件路径，以及失败后的反馈是否为摘要 |
| `submission.json` | 最终接受并交给评估器的实际三字段内容 |
| `evaluation/tools/registry.py` | 自定义final_answer工具的参数及适配 |
| `evaluation/tools/workspace.py` | 文件读取、快照、检查、简短观察和最终渲染 |
| `prompts/agent.md` | 保存全表、文件提交、自检范围与保留数据的提示 |

## 验证

测试覆盖511行表的完整读取、读取后的内容冻结、旧对象提交、非法文件与混合参数、公开字段缺失、行数缩减确认、简短工具历史，以及真实smolagents中的渲染失败与重试。Docker检查还覆盖：打印大表被截断后文件仍完整，修复Altair错误后同一511行表成功渲染。

最终回归95项全部通过，包含7项真实Docker检查，无跳过。模型响应采用脚本模拟，因此这些检查验证传递和执行机制，不代表真实模型一定完成全部搜集。验证日志保存在[validation/file-submission-tests.log](validation/file-submission-tests.log)。
