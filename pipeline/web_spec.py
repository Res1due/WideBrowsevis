"""Draft source-linked task specifications, without formulating benchmark queries."""

from collections import Counter
import json
import os
import re

from discover import add_site, request_json, search_web

CATEGORIES = ("composition", "distribution", "correlation", "trend", "ranking", "comparison")
SYSTEM = (
    "You mine task specifications p=(S, Ω, A, f, χ) for WideBrowseVis. "
    "Return ONLY a JSON array, at most one object per supplied primary source_id. "
    "This is specification mining, NOT final natural-language query generation. "
    "Sources are discovery leads, not verified data. Never claim to have inspected their data. "
    "Do not invent observed counts, verified coverage, units or source contents. "
    "Propose a bounded, checkable scope and explicitly list assumptions needing verification. "
    "Prefer data through 2024. Use 2025 only with a reason, and never propose records describing 2026 or later."
)


def chat(messages, llm, *, timeout=25):
    key = os.environ.get(llm["api_key_env"])
    if not key:
        raise ValueError(f"Set {llm['api_key_env']} to use the web-spec route.")
    body = request_json(f"{llm['base_url'].rstrip('/')}/chat/completions", key=key, payload={
        "model": llm["model"], "messages": messages, "temperature": 0.2,
    }, timeout=timeout)
    try:
        return body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("Unexpected LLM response: missing message content.") from None


def _parse(content):
    if not isinstance(content, str):
        raise ValueError("Expected textual LLM output.")
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip(), flags=re.M).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Accept surrounding prose, but never infer source associations from position.
        start, end = text.find("["), text.rfind("]")
        if start == -1 or end <= start:
            raise ValueError("Could not parse the specification array.") from None
        try:
            data = json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            raise ValueError("Could not parse the specification array.") from None
    if not isinstance(data, list):
        raise ValueError("Expected a JSON array of specifications.")
    return data


def proposal_errors(item):
    errors = []
    scope = item.get("Ω")
    if not isinstance(scope, dict) or not all(
            isinstance(scope.get(k), str) and scope[k].strip() for k in ("scope", "grain", "selection")):
        errors.append("Ω requires non-empty scope, grain and selection")
    attrs = item.get("A")
    if not isinstance(attrs, dict) or not attrs or not all(
            isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip() for k, v in attrs.items()):
        errors.append("A requires field names mapped to definitions")
    for key in ("f", "χ"):
        if not isinstance(item.get(key), str) or not item[key].strip():
            errors.append(f"{key} must be non-empty text")
    if item.get("c_p") not in CATEGORIES:
        errors.append("c_p must be one of the six analytical categories")
    notes = item.get("verification_needed")
    if not isinstance(notes, list) or not notes or not all(isinstance(n, str) and n.strip() for n in notes):
        errors.append("verification_needed must list unresolved source/scope assumptions")
    return errors


def draft_web_specs(domains, settings, websites=None):
    """Use saved discovery leads when supplied; reject ambiguous model/source mappings."""
    specs, rejected = [], []
    lead_count = 0
    for domain in domains:
        if websites is None:
            hits = search_web(domain, domain, settings["web_search"])
        else:
            hits = [(s["url"], s["title"]) for group in websites.get(domain, {}).values() for s in group]
        sites = {}
        for url, title in hits:
            valid = {}
            add_site(valid, url, title)
            for lead in valid.values():
                sites.setdefault(lead["url"], lead)
        sources = []
        for source in sites.values():
            lead_count += 1
            sources.append({"source_id": f"lead_{lead_count:03d}", **source})
        if not sources:
            continue
        prompt = (
            f"Domain: {domain}\nFor each source return: source_id (exactly as supplied), "
            "Ω ({scope: bounded entity/time scope, grain: one row represents what, "
            "selection: explicit inclusion/exclusion rule}), A (object of raw field names to definitions), "
            "f (analysis operation), χ (chart type), c_p (one of " + ", ".join(CATEGORIES) + "), "
            "verification_needed (non-empty array of assumptions to check). "
            "If another supplied lead genuinely complements the first, optionally include "
            "additional_sources (array of objects with source_id and role) and "
            "join_hypothesis (which entity key might be shared). Use exact supplied IDs. "
            "Omit unrelated leads. "
            "Do not output query, reference data, code or width estimates.\n"
            f"Source leads: {json.dumps(sources, ensure_ascii=False)}"
        )
        content = chat([{"role": "system", "content": SYSTEM},
                        {"role": "user", "content": prompt}], settings["llm"])
        try:
            items = _parse(content)
        except ValueError as exc:
            items = []
            rejected.append({"domain": domain, "screen_reason": str(exc)})
        known = {s["source_id"]: s for s in sources}
        counts = Counter(i.get("source_id") for i in items if isinstance(i, dict)
                         and isinstance(i.get("source_id"), str))
        for index, item in enumerate(items, 1):
            sid = item.get("source_id") if isinstance(item, dict) else None
            if not isinstance(sid, str) or sid not in known:
                rejected.append({"domain": domain, "response_index": index,
                                 "screen_reason": "Missing or unknown source_id"})
                continue
            source = known[sid]
            errors = proposal_errors(item)
            if counts[sid] != 1:
                errors.append("Duplicate source_id in model output; association requires review")
            additional = item.get("additional_sources", [])
            join_hypothesis = item.get("join_hypothesis")
            if not isinstance(additional, list) or any(
                    not isinstance(lead, dict) or not isinstance(lead.get("source_id"), str)
                    or lead["source_id"] not in known or not isinstance(lead.get("role"), str)
                    or not lead["role"].strip() for lead in additional):
                errors.append("Additional sources must use supplied IDs and describe their roles")
                additional = []
            source_ids = [sid, *(lead["source_id"] for lead in additional)]
            if len(set(source_ids)) != len(source_ids):
                errors.append("A source can only appear once in a draft")
            if additional and not (isinstance(join_hypothesis, str) and join_hypothesis.strip()):
                errors.append("A proposed multi-source draft requires a join hypothesis")
            if errors:
                rejected.append({"domain": domain, "S": [source], "screen_reason": "; ".join(errors)})
                continue
            sources_for_draft = [source, *(dict(known[lead["source_id"]], role=lead["role"])
                                           for lead in additional)]
            # Whitelist draft fields; provenance and review state are owned by the pipeline.
            specs.append({k: item[k] for k in ("Ω", "A", "f", "χ", "c_p", "verification_needed")} | {
                "domain": domain, "S": sources_for_draft, "route": "web", "review_status": "pending",
                "screen_status": "needs_review", "source_support": "discovery_lead_only",
                "attribute_basis": "llm_hypothesis",
                "w_p": {"status": "unknown", "information": None, "source_breadth": None},
            })
            if additional:
                specs[-1]["Ω"] = {**specs[-1]["Ω"], "join_hypothesis": join_hypothesis}
        used = {s["source_id"] for spec in specs for s in spec["S"]}
        for sid, source in known.items():
            if not counts[sid] and sid not in used:
                rejected.append({"domain": domain, "S": [source],
                                 "screen_reason": "No proposal returned for this source_id"})
    for i, spec in enumerate(specs + rejected, 1):
        spec["id"] = f"spec_{i:03d}"
        if i > len(specs):
            spec.update(route="web", review_status="pending", screen_status="rejected")
    return {"specifications": specs, "screened_out": rejected, "review_notes": [
        "仅起草 task spec；来源标题和链接不是已核实的数据证据。未生成正式 query 或参考答案。",
        "网页候选尚未通过来源支撑、范围、分析适配及广度核验，不属于已确认的 P_keep。",
        "未从模型估算 width；需核实原始来源后再确定记录数量、给定信息和参考资源组成。",
    ]}


def import_web_drafts(bundle):
    """Preserve the original IDs and the limits of the original positional association."""
    specs = []
    for old in bundle["specifications"]:
        spec = {"id": old["id"], "domain": old["domain"], "route": "web", "review_status": "pending",
                "screen_status": "needs_review", "source_support": "legacy_link_unchecked",
                "S": [dict(old["source"], source_id=old["id"])],
                "Ω": {"scope": old["query"], "grain": None, "selection": None},
                "A": {f["name"]: f["definition"] for f in old["fields"]},
                "f": old["analysis"], "χ": old["chart"], "c_p": old["category"],
                "verification_needed": ["核对历史记录中来源与任务的对应关系，补定行粒度和纳入规则",
                                        "核实来源中的字段、范围、已给信息与参考资源清单"],
                "w_p": {"status": "unknown", "information": None, "source_breadth": None}}
        specs.append(spec)
    return {"specifications": specs, "screened_out": [], "imported_run_id": bundle["run_id"],
            "review_notes": ["原始草案按位置关联网页。转换仅保留已有描述，来源关系和缺少的规范要素待复核。"]}
