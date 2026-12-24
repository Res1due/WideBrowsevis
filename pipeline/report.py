"""A readable companion to the machine-readable mining output."""

from collections import Counter, defaultdict
from html import escape
import json
import re

from candidates import scope_key
from web_spec import CATEGORIES
from web_plan import review_order


def summary(result):
    specs = result["specifications"]
    families = defaultdict(list)
    for spec in specs:
        if "requested_domains" in result and spec["S"]:
            families[scope_key(spec)].append(spec)
        elif spec["screen_status"] == "passed_scope_check":
            urls = tuple(sorted({s["url"] for s in spec["S"]}))
            families[(spec["domain"], urls)].append(spec)
    chosen_categories, chosen_domains = Counter(), Counter()
    representatives = []
    for key, variants in sorted(families.items(), key=lambda pair: (len({s["c_p"] for s in pair[1]}), pair[0])):
        rep = min(variants, key=lambda s: (chosen_categories[s["c_p"]], chosen_domains[s["domain"]], s["id"]))
        chosen_categories[rep["c_p"]] += 1
        chosen_domains[rep["domain"]] += 1
        representatives.append({"representative": rep["id"], "alternatives": [s["id"] for s in variants if s != rep],
                                "source_urls": key[1], "domain": rep["domain"]})
    queue = review_order(specs) if result.get("web_previews") else []
    return {
        "review_queue": [s["id"] for s in queue],
        "source_groups": representatives,
        "candidates": len(specs), "screened_out": len(result.get("screened_out", [])),
        "by_status": dict(Counter(s["screen_status"] for s in specs)),
        "by_category": {c: sum(s["c_p"] == c for s in specs) for c in CATEGORIES},
        "by_domain": dict(sorted(Counter(s["domain"] for s in specs).items())),
    }


def cell(value):
    return escape(str(value)).replace("|", "&#124;").replace("\n", " ")


def width_text(w):
    if "information_upper_bound" in w:
        return (f"（信息量上限 {w['information_upper_bound']}，计划资源 {w['source_breadth']}）"
                f" 按拟议的最多 {w['planned_rows']} 行 × {w['columns']} 个待查属性计算")
    if w.get("status") == "planned_sources":
        return f"信息量待核实，计划文档 {w['source_breadth']}"
    if w.get("status") == "conditional":
        return (f"条件估算 {w['information']}，计划文档 {w['source_breadth']} "
                f"（{w['planned_rows']} 行 × {w['columns']} 列 − {w['given']} 个给定槽位）")
    if w.get("source_breadth") is None:
        return "待核实（信息量与计划资源数均未知）"
    planned = w["source_breadth"]
    if w.get("information") is None:
        return f"（信息量待核实，计划资源 {planned}）"
    return (f"（{w['information']}, {planned}），信息量 = {w['planned_rows']} 行 × "
            f"{w['columns']} 列 − {w['given']} 个已给槽位")


def report(bundle):
    stats = bundle["summary"]
    lines = ["# WBV · Task spec 挖掘", "", f"运行：{bundle['run_id']}", "",
             "范围：来源发现 → 规范挖掘 → 初筛 → 候选输出。只实现论文第一阶段。",
             "所有候选仍待人工核实；估计 width 与未知 width 均不是已验证的数据集统计。", "",
             f"候选 {stats['candidates']} · 筛除/生成异常 {stats['screened_out']}", "",
             "| 分析类别 | 候选数 |", "|---|---:|"]
    lines += [f"| {c} | {n} |" for c, n in stats["by_category"].items()]
    lines += ["", "来源线索领域（待核验） " + "、".join(f"{cell(d)} ({n})" for d, n in stats["by_domain"].items()), ""]
    lines += [f"- {cell(n)}" for n in bundle.get("review_notes", [])]
    groups = stats["source_groups"]
    if bundle.get("web_previews"):
        docs = bundle["web_previews"]
        samples = sum(r["status"] == "preview" for r in docs.values())
        widths = [s["w_p"] for s in bundle["specifications"] if s["route"] == "web"]
        lines += ["", f"网页与附件可读 {samples}/{len(docs)}。网页候选 {len(widths)} 条，"
                  f"其中 {sum(w['information'] is not None for w in widths)} 条有条件信息量估算，"
                  f"{sum(w['source_breadth'] is not None for w in widths)} 条列明计划文档数。"
                  "计划文档仍需核实内容、等价格式和来源复用。"]

    if "requested_domains" in bundle:
        lines += ["", "| 领域 | 旧库拟议范围 | 候选 / 预算 | 首阅范围 | 资源组 | 有数值宽度依据 |",
                  "|---|---:|---:|---:|---:|---:|"]
        for d in bundle["requested_domains"]:
            scopes = [g for g in groups if g["domain"] == d]
            widths = [s["w_p"] for s in bundle["specifications"] if s["domain"] == d]
            estimated = sum(w.get("information") is not None or "information_upper_bound" in w for w in widths)
            lines.append(f"| {cell(d)} | {bundle['initial_scopes'][d]} | {len(widths)} / "
                         f"{bundle['quota_per_domain']} | {len(scopes)} | "
                         f"{len({g['source_urls'] for g in scopes})} | {estimated} / {len(widths)} |")
        lines += ["", "每个拟议的收集范围展示一个首阅候选。", ""]
    elif not bundle.get("web_previews"):
        lines += ["", f"通过范围与宽度初筛的候选使用 {len(groups)} 组不同的计划资源。", ""]
    if stats.get("review_queue"):
        lines += ["", "### 优先审阅", "", "按分析类别、领域与主机覆盖排序，同等条件优先考虑大范围和互补来源。下列顺序不改变候选池。", "",
                  " · ".join(stats["review_queue"]), "", "### 全部范围", ""]
    for g in groups:
        lines += [f"- 首阅 {g['representative']}，同范围备选 {', '.join(g['alternatives']) or '无'}"]
    lines += ["", "| 候选 | 类别 | 初筛状态 | 信息量与计划资源数 |", "|---|---|---|---|"]
    for spec in [*bundle["specifications"], *bundle.get("screened_out", [])]:
        if "w_p" in spec:
            lines.append(f"| {spec['id']} | {cell(spec['c_p'])} | {cell(spec['screen_status'])} | {width_text(spec['w_p'])} |")
    for spec in bundle["specifications"]:
        w = spec["w_p"]
        width = width_text(w)
        lines += ["", f"## {spec['id']} · {cell(spec['c_p'])} · {cell(spec['domain'])}", "",
                  f"状态：{spec['screen_status']}；width：{width}；路线：{spec['route']}", "",
                  "| 来源 | 地址 | 拟议作用 |", "|---|---|---|"]
        lines += [f"| {cell(s.get('title', s['source_id']))} | {cell(s['url'])} | {cell(s.get('role', '候选来源'))} |"
                  for s in spec["S"]]
        if spec.get("source_support") == "discovery_lead_only":
            lines += ["", "仅依据标题与网址起草，原文待搜集。"]
        elif spec.get("source_support") == "document_preview":
            lines += ["", "已取得部分预览，字段和覆盖仍待核。"]
        if w.get("resources"):
            lines += ["", "计划文档按规范化地址去重，发布页与附件不可叠加。"]
            for r in w["resources"]:
                lines.append(f"- {cell(r['id'])} · {cell(r['format'])} · {cell(r['url'])}")
        if w.get("axes"):
            lines += ["", "拟议行维度（模型假设）"]
            for a in w["axes"]:
                lines.append(f"- {cell(a['field'])} × {a['count']} · {cell(a['basis'])}")
            lines.append("扣除给定列 " + cell(", ".join(w["given_fields"]) or "无"))
        if w.get("editions"):
            lines += ["", "| 年度 | 有效行 | 不同实体 | 纳入行 | 计数依据 |", "|---|---:|---:|---:|---|"]
            for e in w["editions"]:
                basis = cell(e["error"]) if "error" in e else f"[接口汇总]({e['url']})"
                lines += [f"| {e['year']} | {e.get('rows', '—')} | {e.get('entities', '—')} | {e.get('included', '—')} | {basis} |"]
        if w.get("note"):
            lines += ["", cell(w["note"])]
        if w.get("row_estimate_basis"):
            evidence = w["row_estimate_basis"]
            if "error" in evidence:
                lines += ["", f"来源行数估计失败。{cell(evidence['error'])}"]
            else:
                lines += ["", f"来源原始行数 {evidence['source_rows']}。[接口汇总]({evidence['url']})"]
        if spec.get("attribute_basis"):
            lines += ["", f"属性依据 {cell(spec['attribute_basis'])}"]
        payload = json.dumps({k: spec[k] for k in ("Ω", "A", "f", "χ")}, ensure_ascii=False, indent=2)
        fence = "`" * max(3, 1 + max((len(m) for m in re.findall(r"`+", payload)), default=0))
        lines += ["", fence + "json", payload, fence, "", "待核实："]
        lines += [f"- {cell(n)}" for n in spec["verification_needed"]]
    if bundle.get("discovery_errors"):
        lines += ["", "## 来源发现异常", ""]
        for error in bundle["discovery_errors"]:
            topic = error.get("term") or error.get("topic") or ""
            lines.append(f"- {cell(topic)} · {cell(error['error'])}")
    if bundle.get("supplement_searches"):
        lines += ["", "## 定向补搜", "", "| 领域 | 检索词 | 新增资源 | 错误 |", "|---|---|---:|---|"]
        for item in bundle["supplement_searches"]:
            lines.append(f"| {cell(item['domain'])} | {cell(item['query'])} | "
                         f"{len(item['new_resources'])} | {cell(item.get('error', ''))} |")
    rejected = bundle.get("screened_out", [])
    if rejected:
        lines += ["", "## 筛除与生成异常", "", "| ID | 领域 | 原因 |", "|---|---|---|"]
        lines += [f"| {s['id']} | {cell(s['domain'])} | {cell(s['screen_reason'])} |" for s in rejected]
    series = bundle.get("series_screening", [])
    if series:
        lines += ["", "## 年度来源筛查", "", "| 领域 / 系列 | 门户 | 年度状态 | 生成数 | 未生成原因 |", "|---|---|---|---:|---|"]
        for item in series:
            editions = "; ".join(f"{e['year']}: {e['status']}" for e in item["editions"])
            lines.append(f"| {cell(item['domain'])} / {cell(item['series'])} | {cell(item['portal'])} | {cell(editions)} | {item['proposals']} | {cell(item.get('screen_reason', ''))} |")
    sources = bundle.get("source_screening", [])
    if sources:
        lines += ["", "## 未进入年度挖掘的来源", "", "| 来源 ID | 标题 | 原因 |", "|---|---|---|"]
        lines += [f"| {cell(s['source_id'])} | {cell(s['title'])} | {s['reason']} |" for s in sources]
    return "\n".join(lines) + "\n"
