"""Expand one mining run into reviewable single-spec and combined drafts."""

from collections import Counter
import json
import os
import re

from discover import chat
from time_scope import check as check_time_scope
from web_spec import CATEGORIES, _parse

MIN_SLOTS = 1200
NON_BUSINESS_FIELDS = {"source", "source_url", "source_link", "source_id", "source_dataset", "rank",
                       "row_number", "audit_id", "record_url", "provenance"}


def text_field(value):
    return isinstance(value, str) and bool(value.strip())


def validate(item, mode, inputs, last_year=2024):
    if not isinstance(item, dict):
        raise ValueError("expected a draft object")
    ids = item.get("spec_ids")
    if (not isinstance(ids, list) or not ids or any(not isinstance(i, str) or i not in inputs for i in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError("invalid spec_ids")
    if (mode == "single" and len(ids) != 1) or (mode == "combined" and len(ids) < 2):
        raise ValueError("spec_ids do not match generation route")
    scope = item.get("scope")
    if (not isinstance(scope, dict) or not all(text_field(scope.get(k)) for k in ("grain", "entities", "selection"))
            or "period" not in scope or (scope["period"] is not None and not text_field(scope["period"]))):
        raise ValueError("scope requires grain, entities, period and selection")
    attrs = item.get("attributes")
    if not isinstance(attrs, dict) or not attrs or not all(text_field(k) and text_field(v) for k, v in attrs.items()):
        raise ValueError("attributes must map business fields to descriptions")
    if any(re.sub(r"[^a-z0-9]+", "_", k.casefold()).strip("_") in NON_BUSINESS_FIELDS for k in attrs):
        raise ValueError("attributes include a source, ranking or audit field")
    if not text_field(item.get("query")) or item.get("category") not in CATEGORIES:
        raise ValueError("missing query or analytical category")
    notes = item.get("verification_needed")
    if not isinstance(notes, list) or not notes or not all(text_field(n) for n in notes):
        raise ValueError("missing verification notes")
    temporal = check_time_scope(scope, last_year)
    if temporal["status"] == "exceed":
        raise ValueError("temporal scope exceeds cutoff: " + temporal["reason"])

    linked = [{s["url"] for s in inputs[i]["S"]} for i in ids]
    allowed = set().union(*linked)
    sources = item.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ValueError("missing source roles")
    urls, leads = set(), False
    for source in sources:
        if not isinstance(source, dict) or not text_field(source.get("role")):
            raise ValueError("each source needs a role")
        if "url" in source:
            url = source["url"]
            if not isinstance(url, str) or url not in allowed or url in urls:
                raise ValueError("invented or duplicate source URL")
            urls.add(url)
        elif text_field(source.get("lead")):
            leads = True
        else:
            raise ValueError("unlinked sources require a search lead")
    if not all(urls & known for known in linked):
        raise ValueError("each referenced spec needs a corresponding source URL")
    if mode == "combined" and len(urls) < 2:
        raise ValueError("combined drafts require at least two distinct input resources")

    w = item.get("width_estimate")
    if (not isinstance(w, dict) or type(w.get("rows")) is not int or w["rows"] < 1
            or type(w.get("given")) is not int or w["given"] < 0 or not text_field(w.get("assumptions"))):
        raise ValueError("width requires positive integer rows, non-negative integer given and assumptions")
    slots = w["rows"] * len(attrs) - w["given"]
    if slots < MIN_SLOTS:
        raise ValueError(f"recomputed width {slots} is below {MIN_SLOTS}")
    notes = list(notes)
    if temporal["status"] == "pending":
        notes.append("时间范围待核验：" + temporal["reason"])
    return {k: item[k] for k in ("spec_ids", "scope", "attributes", "query", "category", "sources")} | {
        "verification_needed": notes, "route": mode, "review_status": "pending", "time_scope": temporal,
        "domains": list(dict.fromkeys(inputs[i]["domain"] for i in ids)),
        "width_estimate": {"rows": w["rows"], "columns": len(attrs), "given": w["given"], "slots": slots,
                           "assumptions": w["assumptions"], "linked_resources": len(urls),
                           "planned_resources": None if leads else len(urls)},
    }


def expand_specs(specs, llm, template, last_year=2024):
    if specs and not os.environ.get(llm["api_key_env"]):
        raise ValueError(f"Set {llm['api_key_env']} before expanding task specs.")
    candidates, rejected, seen = [], [], set()
    inputs = {s["id"]: s for s in specs}
    if specs:
        prompt = (template.replace("{{LAST_YEAR}}", str(last_year))
                  .replace("{{SPEC_JSON}}", json.dumps(specs, ensure_ascii=False, separators=(",", ":"))))
        try:
            proposals = _parse(chat([{"role": "user", "content": prompt}], llm, timeout=160))
        except (ValueError, OSError) as exc:
            proposals = []
            rejected.append({"input_spec_ids": list(inputs), "reason": str(exc)})
        for item in proposals:
            ids = item.get("spec_ids") if isinstance(item, dict) else None
            mode = "combined" if isinstance(ids, list) and len(ids) > 1 else "single"
            try:
                draft = validate(item, mode, inputs, last_year)
            except ValueError as exc:
                rejected.append({"route": mode, "reason": str(exc), "draft": item})
                continue
            scope = tuple(normalize(draft["scope"][k]) for k in ("grain", "entities", "period", "selection"))
            urls = tuple(sorted(s["url"] for s in draft["sources"] if "url" in s))
            attrs = tuple(sorted(normalize(k) for k in draft["attributes"]))
            identity = (urls, scope, attrs, draft["category"])
            if identity in seen:
                rejected.append({"route": mode, "reason": "duplicate scope and attributes", "draft": draft})
                continue
            seen.add(identity)
            candidates.append({"id": f"draft_{len(candidates) + 1:03d}", **draft})
    counts = Counter(d["route"] for d in candidates)
    return {"candidates": candidates, "rejected": rejected,
            "summary": {"single": counts["single"], "combined": counts["combined"],
                        "rejected": len(rejected), "model_calls": int(bool(specs))}}


def normalize(value):
    return re.sub(r"\W+", "", (value or "").casefold())


def expansion_report(bundle):
    from report import cell

    stats = bundle["summary"]
    lines = ["# WBV 候选实例扩写", "", f"原 spec 运行 {bundle['specs_run_id']}", "",
             f"单条扩写 {stats['single']} 项，组合扩写 {stats['combined']} 项，未保留 {stats['rejected']} 项。",
             "宽度基于草案提出的范围和属性计算。来源覆盖和统计口径待人工核验。", "",
             "| 候选 | 方式 | 引用 spec | 预估待查槽位 | 已列资源 |", "|---|---|---|---:|---:|"]
    for draft in bundle["candidates"]:
        w = draft["width_estimate"]
        lines.append(f"| {draft['id']} | {draft['route']} | {', '.join(draft['spec_ids'])} | "
                     f"{w['slots']} | {w['linked_resources']} |")
    for draft in bundle["candidates"]:
        w = draft["width_estimate"]
        lines += ["", f"## {draft['id']} · {cell(' / '.join(draft['domains']))}", "",
                  cell(draft["query"]), "", f"预估 {w['rows']} × {w['columns']} − {w['given']} = {w['slots']}。"
                  f"{cell(w['assumptions'])}", "", "来源与用途"]
        for source in draft["sources"]:
            lines.append(f"- {cell(source.get('url') or source['lead'])} · {cell(source['role'])}")
        lines += ["", "待核实事项"]
        lines.extend(f"- {cell(note)}" for note in draft["verification_needed"])
    if bundle["rejected"]:
        lines += ["", "## 未保留的原因", ""]
        for reason, count in Counter(s["reason"] for s in bundle["rejected"]).most_common():
            lines.append(f"- {count} 项 · {cell(reason)}")
    return "\n".join(lines) + "\n"
