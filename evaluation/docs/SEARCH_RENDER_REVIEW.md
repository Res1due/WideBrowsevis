# 最近Search渲染失败的原因核查

核查范围：2026-11-27最近三次实例1的原生Search提交。只做离线诊断，没有模型API调用，没有改写原始提交、分数、配置、prompt或Docker镜像。

## 结论

失败来源有三部分：生成代码违反Altair组合规则；当前镜像中Altair对未命名图层的一处内部处理边界；Search只提交一次代码，没有本地执行错误反馈。复杂分面、参考线、多数据源和点选联动让这些问题更容易同时出现。

不能把三次失败统一归因于模型不够强，也不能归因于Docker和prompt版本不同。最近三次属于同一复杂实例，不足以估计所有实例的Search渲染失败率。

## 最近三次记录

| 运行ID | 模型 | 提交行数 | 首次阻塞 | 离线诊断结果 |
| --- | --- | ---: | --- | --- |
| 20261127T084131Z-8b2831 | GPT-5 | 97 | facet＋layer＋selection再vconcat时UndefinedType.rsplit | 临时副本只给首个参考线层显式命名，完整渲染成功 |
| 20261127T084833Z-d66bb3 | GPT-5.5 | 40 | 不同表的图层合并后分面，顶层没有data | 临时副本指定分面顶层数据后，继续暴露FacetChart.height错误 |
| 20261127T085013Z-6e5e56 | GPT-6-luna | 20 | 同上 | 指定顶层数据后，也继续暴露FacetChart.height错误 |

三次原始提交均未进入L1—L3正式评分。诊断副本的可渲染不代表数据、交互或任务语义正确，不用它替换官方结果。

## 1. 数据层级错误：两次独立提交命中同一个规则

GPT-5.5的散点使用agg表，参考线使用ref表，标注使用ann表。GPT-6-luna同样混用了聚合表和参考线表。这样的代码无法自动提升出一个共享的分面数据源：

```python
alt.layer(
    alt.Chart(agg).mark_point(),
    alt.Chart(ref).mark_line(),
    alt.Chart(ann).mark_text()
).facet(column='award:N')
```

Altair在创建FacetChart时直接拒绝：Facet charts require data to be specified at the top level。这是生成代码的组合规则错误，发生在绘图对象创建阶段，尚未进入Vega、L2或L3。

离线最小例子中，两个不同数据源的图层分面失败；显式给facet指定父数据后可渲染。这仅验证数据层级要求，不保证所有多数据源任务按同一种方式处理就语义正确。

## 2. 子图尺寸错误被前一个错误遮住

两份代码都在facet之后给FacetChart本身设置width/height。完整日志最初只显示数据层级错误；诊断副本绕过第一个错误后，才执行到第二个错误。

一般写法应在单图/图层子规范上设置尺寸，再进行facet或concat，例如：

```python
layered = alt.layer(..., data=shared_data).properties(width=260, height=260)
chart = layered.facet(column='award:N')
```

这解释了为什么只修复首条日志不能保证代码马上可运行。最近Agent海冰测试也两次遇到FacetChart.height错误，模型根据render_chart反馈才改好。

## 3. GPT-5命中了当前Altair内部未命名处理边界

触发条件：带选择参数的图层图先facet，再与明细图vconcat；第一个子图层没有显式名称。当前镜像的Altair内部调用_view_base_for_chart，直接对obj.name执行rsplit，没有处理Undefined。

以下最小例子在同一Docker中复现了原始异常：

```python
p = alt.selection_point(fields=['x'])
a = alt.Chart(df).mark_line().encode(x='x:Q', y='y:Q')
b = alt.Chart(df).mark_point().encode(x='x:Q', y='y:Q').add_params(p)
f = alt.layer(a, b).facet(column='g:N')
d = alt.Chart(df).transform_filter(p).mark_text().encode(text='x:Q')
chart = alt.vconcat(f, d)
```

给a增加properties(name='reference_line')后，最小例子渲染成功。原GPT-5完整提交的临时副本仅对ref_y_eq_x增加显式名称，也成功渲染。因此可以确认这个失败受当前库内部的空名称处理影响，不只是任务数据搜集不完整或Python语法错误。

这不证明其他Altair版本不存在该问题，也不代表应立即升级/降级。本次只验证当前镜像，没有修改库源码。

## 4. 环境核验

Docker实际包版本：pandas 3.0.6、Altair 6.3.0、vl-convert-python 1.9.0.post1，与三次generation_request.json中的环境声明一致。

相同镜像中实例1的Gold代码和511行Gold表重新渲染成功。Gold使用共享顶层数据、子图尺寸和显式图层名称。环境能运行复杂图表，但不代表环境没有特定组合边界。

## 5. 为什么Search更容易留下最终错误

`evaluation/generation/native.py`先完成一次原生搜索生成请求并解析最终JSON，然后`evaluation/pipeline.py`调用离线rendering.render。厂商web_search只提供联网工具，没有本地Docker试画工具，也收不到后续渲染错误。格式错误、语义错误和渲染错误不会反馈给生成模型。

Agent使用相同renderer，但有render_chart工具并能接收报错。海冰那次Agent出现两次同类尺寸错误后自行修改；最终成功不代表Agent从不写错代码，而是中间错误能被修正。

另一个框架差异：run_max_retries只在Agent运行时进入重试元数据。Search遇到提交/渲染失败没有整轮重试。API网络重试与执行代码修复是不同机制。Search模式的completion_failed目前CLI退出码仍为0，批量统计须读取scores.json的status，不能只看进程退出码。

本次三种模型的推理强度均为low，但没有做推理强度对照，不能把low认定为已证实的渲染失败原因。

## 建议顺序

1. 先处理当前库可复现的边界，并统一验证参考图和各模式，避免把环境缺陷全部归给生成模型。
2. 公共prompt只补通用组合约束：分面父数据、子图宽高、复杂选择图层显式命名。无需实例专属模板或Gold代码。
3. 纯Search继续保留一次提交的定义。若要验证有限轮渲染报错反馈的效果，应明确记录与纯Search的区别，限制为公开输入和自身错误，不提供Gold或评分反馈。
4. 将渲染失败归类为代码API误用、库/编译边界、资源问题，而不是把所有失败合并成模型能力不足。可另报数据诊断，但不偷偷替换官方提交或分数。

## 复核文件

- [八项离线诊断的代码、原始错误与结果](validation/search_render_review.json)
- [GPT-5原始提交](/Users/resii/Desktop/widebrowse-vis/runs/20261127T084131Z-8b2831/viz_code.py)
- [GPT-5.5原始提交](/Users/resii/Desktop/widebrowse-vis/runs/20261127T084833Z-d66bb3/viz_code.py)
- [GPT-6-luna原始提交](/Users/resii/Desktop/widebrowse-vis/runs/20261127T085013Z-6e5e56/viz_code.py)
- [官方组合图文档](https://altair-viz.github.io/user_guide/compound_charts.html)
- [官方尺寸设置文档](https://altair-viz.github.io/user_guide/customization.html)

离线诊断仅验证构造、规范及PNG可输出，没有测试诊断副本的真实点击交互，也没有重新评分。
