"""Draft source-linked task specifications, without formulating benchmark queries."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import logging
from web_probe import inspect_sites
from web_plan import GUIDE, documents, estimate, resource_key
import json
import re

from discover import add_site, chat, search_web
from time_scope import check as check_time_scope
from time_scope import review as review_time_scope

CATEGORIES = ("composition", "distribution", "correlation", "trend", "ranking", "comparison")
SYSTEM = (
    "You mine task specifications p=(S, Ω, A, f, χ) for WideBrowseVis. "
    "Return ONLY a JSON array, at most one object per supplied primary source_id. "
    "This is specification mining, NOT final natural-language query generation. "
    "Sources are discovery leads, not verified data. Never claim to have inspected their data. "
    "Do not invent observed counts, verified coverage, units or source contents. "
    "Propose a bounded, checkable scope and explicitly list assumptions needing verification. "
)


def system_prompt(settings):
    last_year = settings.get("mining", {}).get("last_year", 2024)
    return SYSTEM + (
        f"Restrict observations, events, statistical periods, and entity selection criteria to "
        f"December 31, {last_year} or earlier. Later publications may be used for historical observations. "
        f"Specify a verifiable historical scope for continuously updated resources. "
        f"Flag unresolved temporal coverage for manual review."
    )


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


def proposal_errors(item, last_year=2024):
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
    if isinstance(scope, dict):
        temporal = check_time_scope(scope, last_year)
        if temporal["status"] == "exceed":
            errors.append("temporal scope exceeds cutoff: " + temporal["reason"])
    return errors


def draft_web_specs(domains, settings, websites=None, queries=None):
    """Use saved discovery leads when supplied; reject ambiguous model/source mappings."""
    if websites is not None and settings.get("web_search", {}).get("preview_documents"):
        selected = {d: websites.get(d, {}) for d in domains}
        previews = inspect_sites(selected)
    else:
        previews = None

    def worker(pair):
        n, domain = pair
        try:
            return _domain(domain, settings, websites, previews, n)
        except (OSError, ValueError) as exc:
            return [], [{"domain": domain, "screen_reason": str(exc)}]

    specs, rejected = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for drafts, errors in pool.map(worker, enumerate(domains)):
            specs.extend(drafts)
            rejected.extend(errors)
    fallback, issues, joined, errors = [], [], [], []
    if previews:
        # A failed preview only changes what we know, not whether a lead is useful.
        missing = {d: {"unread": [v["S"][0] for v in rejected
                                   if v["domain"] == d and v["screen_reason"] == "No readable preview"]}
                   for d in domains}
        fallback, issues = title_drafts(missing, settings)
    if previews and queries and len(selected) > 1:
        joined, errors = paired_specs(selected, queries, previews, settings)
        if settings["web_search"].get("explore_joins"):
            ideas, issues_extra = paired_specs(selected, queries, previews, settings, exploratory=True)
            joined.extend(ideas)
            errors.extend(issues_extra)
    return assemble_web_specs(specs, rejected, previews, fallback, issues, joined, errors)


def assemble_web_specs(specs, rejected, previews, fallback, issues, joined, errors):
    specs = [*specs, *fallback]
    seen_pairs = {frozenset(resource_key(r["url"]) for r in s["S"]) for s in specs}
    for candidate in joined:
        pair = frozenset(resource_key(r["url"]) for r in candidate["S"])
        if pair not in seen_pairs:
            specs.append(candidate)
            seen_pairs.add(pair)
    used = {r["url"] for s in specs for r in s["S"]}
    rejected = [s for s in [*rejected, *issues, *errors]
                if s["screen_reason"] != "No readable preview"
                and not (s["screen_reason"] == "No proposal returned for this source_id"
                         and s["S"][0]["url"] in used)]
    for i, spec in enumerate(specs + rejected, 1):
        spec["id"] = f"spec_{i:03d}"
        if i > len(specs):
            spec.update(route="web", review_status="pending", screen_status="rejected")
    return {"specifications": specs, "screened_out": rejected, "web_previews": previews or {},
            "review_notes": ["网页规范待核实，预览只覆盖部分正文或附件。计划资源数及条件估算不代表实测广度。"]}


def title_drafts(missing, settings):
    """Keep plausible titles as directions for manual collection, even without a preview."""
    def worker(pair):
        n, domain = pair
        try:
            return _domain(domain, settings, missing, None, n, titles=True)
        except (OSError, ValueError) as exc:
            return [], [{"domain": domain, "screen_reason": str(exc)}]
    specs, errors = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for drafts, issues in pool.map(worker, enumerate(missing)):
            specs.extend(drafts)
            errors.extend(issues)
    return specs, errors


def paired_specs(selected, queries, previews, settings, *, exploratory=False):
    """Pool compatible leads across domain boundaries, anchored to the primary domain."""
    groups = {}
    for domain, topics in selected.items():
        for lang, query in queries.get(domain, {}).items():
            for lead in topics.get(query, []):
                if exploratory or previews.get(lead["url"], {}).get("status") == "preview":
                    groups.setdefault(lang, {}).setdefault(lead["url"], (domain, lead))

    def pair(lang):
        leads = groups[lang]
        if len({resource_key(url)[0] for url in leads}) < 2:
            return [], []
        try:
            data = {lang: {"leads": [lead for _, lead in leads.values()]}}
            return _domain(lang, settings, data, None if exploratory else previews, 0, leads)
        except (ValueError, OSError) as exc:
            return [], [{"domain": lang, "screen_reason": str(exc)}]

    specs, errors = [], []
    seen = set()
    with ThreadPoolExecutor(max_workers=3) as pool:
        for proposals, issues in pool.map(pair, groups):
            errors.extend(issues)
            for spec in proposals:
                key = frozenset(resource_key(s["url"]) for s in spec["S"])
                if key not in seen:
                    specs.append(spec)
                    seen.add(key)
    return specs, errors


def _domain(domain, settings, websites, previews, n, pairing=None, repair=False, titles=False):
    specs, rejected = [], []
    last_year = settings.get("mining", {}).get("last_year", 2024)
    logging.info("Drafting web specs for %s", domain)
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
    inputs = []
    for i, source in enumerate(sites.values(), 1):
        lead = {"source_id": f"lead_{n+1}_{i:03d}" if n else f"lead_{i:03d}", **source}
        if titles:
            lead["source_id"] = f"title_{n+1}_{i:03d}"
        if pairing:
            prefix = "pair" if previews is not None else "idea"
            lead.update(source_id=f"{prefix}_{domain}_{i:03d}", lead_domain=pairing[source["url"]][0])
        payload = dict(lead)
        if previews is not None:
            payload["documents"] = documents(lead, previews)
            if not payload["documents"]:
                rejected.append({"domain": domain, "S": [lead], "screen_reason": "No readable preview"})
                continue
        sources.append(lead)
        inputs.append(payload)
    if not sources:
        return specs, rejected
    prompt = (
        f"Domain: {domain}\nFor each source return: source_id (exactly as supplied), "
        "Ω ({scope: bounded entity/time scope, grain: one row represents what, "
        "selection: explicit inclusion/exclusion rule}), A (object of raw field names to definitions), "
        "f (analysis operation), χ (chart type), c_p (one of " + ", ".join(CATEGORIES) + "), "
        "verification_needed (non-empty array of assumptions to check). "
        "If another supplied lead genuinely complements the first, optionally include "
        "additional_sources (array of objects with source_id and role) and "
        "join_hypothesis (which entity key might be shared). Use exact supplied IDs. "
        "Omit unrelated leads. Check that the actual records fit the domain. "
        "A shared portal or a keyword match alone is insufficient. "
        "Do not output query, reference data, code or width estimates.\n"
        f"Source leads: {json.dumps(inputs, ensure_ascii=False)}"
    )
    system = system_prompt(settings) + (GUIDE if previews is not None else "")
    if titles:
        system += (
            " These links could not be previewed. Suggest useful directions for later manual collection "
            "from specific report titles even when exact schema, coverage or downloads remain uncertain. "
            "Prefer long historical panels, multiple complementary sources with join keys, and diverse "
            "hosts and purposes across all six categories. Do not invent evidence. Keep Chinese descriptions "
            "brief. Use an object of strings for A. For duplicate portals choose one primary proposal."
        )
    if pairing:
        if previews is None:
            system += (" Manual collection brainstorming only. Suggest up to 5 distinct combinations "
                       "in Chinese based on titles and URLs, especially cross-domain panels sharing "
                       "a geography and historical window. Explain where to look, use provisional "
                       "keys and clearly mark unverified alignment. Prefer 3 complementary publishers "
                       "when useful. No width estimates. Do not require confirmed downloads.")
        system += (
            " This pass overrides category quotas. Return at most FIVE genuinely multi-source proposals "
            "for this language group, or [] if unsuitable. Use at least two DIFFERENT hosts with actual "
            "complementary metrics, not mirrors. Prefer a panel over multiple years and regions. "
            "Require matching geography, historical period and units. Never join unrelated populations. "
            "Define primary_role, additional_sources with their roles, join_keys (array of field names in A), "
            "join_hypothesis describing granularity, common period, unit alignment and deduplication. "
            "Use the primary source's lead_domain as the topic. Do not fill quotas."
        )
    if repair:
        system += (' Previous proposals failed structural validation. Return at most 4 concise objects. '
                   'A MUST be a JSON object of nonempty strings, e.g. {"year":"观察年度","value":"原始数值"}. '
                   'Use only supplied IDs, no markdown and no nested field descriptions.')
    content = chat([{"role": "system", "content": system},
                    {"role": "user", "content": prompt}], settings["llm"], timeout=240)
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
        errors = proposal_errors(item, last_year)
        temporal = check_time_scope(item["Ω"], last_year) if isinstance(item.get("Ω"), dict) else {}
        if temporal.get("status") == "pending" and isinstance(item.get("verification_needed"), list):
            item["verification_needed"].append("时间范围待核验：" + temporal["reason"])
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
        if pairing:
            keys = item.get("join_keys")
            role = item.get("primary_role")
            if not additional or not isinstance(role, str) or not role.strip():
                errors.append("Missing complementary role")
            if (not isinstance(keys, list) or not keys or not isinstance(item.get("A"), dict)
                    or not all(isinstance(k, str) and k in item["A"] for k in keys)):
                errors.append("Missing join keys in A")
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
        if previews is not None:
            specs[-1].update(source_support="document_preview", attribute_basis="preview_hypothesis",
                             w_p=estimate(item, sources_for_draft, previews))
        if pairing:
            spec = specs[-1]
            resources = spec["w_p"].get("resources", []) if previews is not None else spec["S"]
            if len({resource_key(r["url"])[0] for r in resources}) < 2:
                rejected.append({"domain": domain, "screen_reason": "Insufficient distinct preview hosts"})
                specs.pop()
                continue
            spec.update(domain=source["lead_domain"], pairing_language=domain)
            spec["S"][0] = dict(source, role=role)
            spec["Ω"] = dict(spec["Ω"], join_keys=keys)
        if additional:
            specs[-1]["Ω"] = {**specs[-1]["Ω"], "join_hypothesis": join_hypothesis}
    if (previews is not None and not repair and not specs and not pairing
            and any(e["screen_reason"] != "No readable preview" for e in rejected)):
        logging.info("Retrying malformed proposals for %s", domain)
        return _domain(domain, settings, websites, previews, n, repair=True)
    if pairing:
        return specs, rejected
    used = {s["source_id"] for spec in specs for s in spec["S"]}
    for sid, source in known.items():
        if not counts[sid] and sid not in used:
            rejected.append({"domain": domain, "S": [source],
                             "screen_reason": "No proposal returned for this source_id"})
    return specs, rejected


def import_web_drafts(bundle, last_year=2024):
    """Preserve the original IDs and the limits of the original positional association."""
    specs, rejected = [], []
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
        temporal = review_time_scope(old["query"], last_year)
        if temporal["status"] == "exceed":
            rejected.append(dict(spec, screen_status="rejected",
                                 screen_reason="时间范围晚于截止日：" + temporal["reason"]))
            continue
        if temporal["status"] == "pending":
            spec["verification_needed"] = [*spec["verification_needed"], "时间范围待核验：" + temporal["reason"]]
        specs.append(spec)
    return {"specifications": specs, "screened_out": rejected, "imported_run_id": bundle["run_id"],
            "review_notes": ["原始草案按位置关联网页。转换仅保留已有描述，来源关系和缺少的规范要素待复核。"]}
