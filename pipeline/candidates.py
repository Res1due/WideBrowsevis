"""Generate proposals from source metadata and organize them for first review."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
import re
from urllib.parse import urlencode

from discover import catalog_hits, request_json, source_record
from mine import IDENTIFIER_TOKENS, edition, entity_field, mine
from time_scope import review as review_time_scope

NON_MEASURES = IDENTIFIER_TOKENS | {
    "address", "coordinate", "coordinates", "district", "identifier", "postal", "zipcode",
    "addressnum", "councildistrict", "xcoordinate", "ycoordinate", "geoid", "objectid",
}
GROUP_TERMS = {"borough", "category", "city", "class", "country", "district", "group", "mode",
               "region", "sector", "state", "status", "type"}


def resource_drafts(source, domain, top_k, last_year=2024):
    """Keep variants small and derive attributes directly from the catalog schema."""
    title = source["title"]
    family = edition(title)
    if family and family[1] > last_year:
        return
    measures = [(k, v["label"]) for k, v in source["columns"].items()
                if not NON_MEASURES.intersection(k.casefold().split("_"))
                and not re.search(r"\b(?:zip ?code|postal code|house number|council district|[xy] coordinate)\b",
                                  v["label"].casefold())
                and not re.match(r"q\d", k)]
    categories = [(k, v["label"]) for k, v in source.get("dimensions", {}).items()
                  if GROUP_TERMS.intersection(k.casefold().split("_")) and not re.match(r"q\d", k)]
    categories.sort(key=lambda field: (not field[0].endswith(("_type", "_category")), field[0]))
    dates = list(source.get("temporal_fields", {}))
    entity, _, label = entity_field([(None, source)])
    identity = {entity: label} if entity else {}
    year_mentions = re.findall(r"\b(?:19|20)\d{2}\b", title)
    time_field = next((field for field in dates
                       if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", field)), None)
    cutoff = f"{last_year}-12-31"
    selection = "暂按来源中的全部记录估计，人工确认适用的过滤与缺失规则"
    if time_field:
        selection = (f"仅保留 {source['temporal_fields'][time_field]}（{time_field}）不晚于 {cutoff} 的记录，"
                     "其余按来源记录估计，人工确认适用的过滤与缺失规则")
    scope = {"scope": f"《{title}》所覆盖的来源记录",
             "grain": "每条来源记录一行，具体记录单位待核实",
             "selection": selection,
             "time_hint": dates or year_mentions,
             "time_field": time_field,
             "time_end": cutoff if time_field else None,
             "key_hint": [entity] if entity else []}
    temporal = review_time_scope(" ".join([title, scope["scope"], scope["selection"]]), last_year)
    if temporal["status"] == "exceed":
        return
    variants = []
    if categories:
        group, group_label = categories[0]
        variants.append(("composition", "条形图", f"按 {group_label} 统计记录数量与占比。",
                         {**identity, group: group_label}, None))
    if measures:
        metric, metric_label = measures[0]
        variants.append(("distribution", "箱线图", f"描述 {metric_label} 的分布。",
                         {**identity, metric: metric_label}, None))
        if categories:
            variants.append(("comparison", "分组箱线图", f"按 {group_label} 比较 {metric_label} 的分布。",
                             {**identity, group: group_label, metric: metric_label}, None))
        if dates:
            date = dates[0]
            date_label = source["temporal_fields"][date]
            variants.append(("trend", "折线图", f"按 {date_label} 分期比较 {metric_label} 的中位数。",
                             {**identity, date: date_label, metric: metric_label}, None))
        if entity:
            variants.append(("ranking", "条形图", f"按 {metric_label} 排列入选记录。",
                             {**identity, metric: metric_label}, top_k))
    source_warning = bool(re.search(r"\b(deprecated|retired|superseded)\b", title, re.I))
    family = edition(title)
    family_label = family[0] if family else title.casefold()
    for category, chart, analysis, attrs, limit in variants:
        proposed = scope.copy()
        width = {"status": "unknown", "information": None, "source_breadth": 1,
                 "note": "计划使用一个目录资源，符合规则的记录总数待核实。"}
        if limit:
            proposed["top_k"] = limit
            proposed["selection"] = f"拟取 {metric_label} 最高的最多 {limit} 条记录，确认实体键和同值规则。"
            width.update(status="upper_bound", information_upper_bound=limit * len(attrs),
                         planned_rows=limit, columns=len(attrs), given=0,
                         note="按提议的排名行数上限计算，实际纳入行数待核实。")
        yield {
            "domain": domain, "route": "catalog", "source_support": "metadata_only",
            "resource_family": [source["portal"], family_label], "record_basis": "catalog_rows",
            "discovery_query": source.get("supplement_queries", {}).get(domain),
            "review_status": "pending", "screen_status": "needs_review", "S": [
                {"source_id": source["id"], "title": title, "url": source["data_url"],
                 "role": "界定范围并提供候选属性"}],
            "Ω": proposed, "A": attrs, "attribute_basis": "catalog_label", "f": analysis,
            "χ": chart, "c_p": category, "w_p": width,
            "verification_needed": ["确认记录单位、范围及实际统计期", "核对字段定义、缺失规则与数据覆盖"]
                                   + (["核对动态来源的时间字段与截至 %s 的有效记录筛选" % cutoff]
                                      if time_field else ["确认来源实际数据覆盖时间是否不晚于 %s" % cutoff])
                                   + (["时间范围待核验：" + temporal["reason"]] if temporal["status"] == "pending" else [])
                                   + (["标题标记资源已停用或被替代，查看现行资源"] if source_warning else []),
            "source_warning": source_warning,
        }


def scope_key(spec):
    urls = tuple(sorted({s["url"] for s in spec["S"]}))
    scope = spec["Ω"]
    return (spec["domain"], urls, *(str(scope.get(k, "")) for k in ("scope", "grain", "selection")))


def catalog_drafts(registry, domains, config):
    """Keep the established series templates and add scopes from individual resources."""
    output = []
    annual = mine(registry, config)["specifications"]
    for s in registry["sources"]:
        for domain in sorted(set(s["domains"]).intersection(domains)):
            output.extend(resource_drafts(s, domain, config["records_per_edition"],
                                          config.get("last_year", 2024)))
    for spec in annual:
        if spec["domain"] in domains:
            spec.update(screen_status="needs_review", attribute_basis="catalog_label",
                        resource_family=[spec["S"][0]["source_id"].split("/")[0], spec["series"]])
            output.append(spec)
    return output


def prioritize(specs, domains, budget):
    """Choose a first draft per proposed scope before spending budget on variants."""
    output = []
    for domain in domains:
        scopes = defaultdict(list)
        seen = set()
        for spec in specs:
            if spec["domain"] != domain:
                continue
            scope = scope_key(spec)
            variant = (scope, tuple(sorted(spec["A"])), spec["f"], spec["χ"])
            if variant not in seen:
                scopes[scope].append(spec)
                seen.add(variant)
        # Value a fresh series and scope before another variant from a familiar series.
        groups = defaultdict(list)
        for key, variants in scopes.items():
            first = variants[0]
            family = tuple(first.get("resource_family", key[1]))
            group = (first["discovery_query"],) if first.get("discovery_query") else family
            groups[group].append(variants)
        for group in groups.values():
            group.sort(key=lambda variants: variants[0].get("source_warning", False))
        scopes_in_order = [scope for row in zip_longest(*groups.values()) for scope in row if scope]
        picks = 0
        category_counts = Counter()
        while scopes_in_order and picks < budget:
            for variants in scopes_in_order:
                if picks == budget:
                    break
                spec = min(variants, key=lambda candidate: category_counts[candidate["c_p"]])
                output.append(spec)
                category_counts[spec["c_p"]] += 1
                variants.remove(spec)
                picks += 1
            scopes_in_order = [variants for variants in scopes_in_order if variants]
    return output


def supplement_catalog(registry, domain, terms, config):
    """Append relevant concrete catalog hits for one domain, keeping the searches auditable."""
    existing = {s["id"]: s for s in registry["sources"]}
    evidence = []
    for term in terms:
        entry = {"domain": domain, "query": term, "new_resources": []}
        evidence.append(entry)
        try:
            hits = catalog_hits(term, config)
        except (OSError, ValueError) as exc:
            entry["error"] = str(exc)
            continue
        keywords = set(re.findall(r"[a-z]+", term.casefold()))
        hosts = Counter()
        for hit in hits:
            title = hit["resource"]["name"].casefold()
            if not all(re.search(rf"\b{word}s?\b", title) for word in keywords):
                continue
            try:
                source = source_record(hit)
            except ValueError:
                continue
            previous = existing.get(source["id"])
            if previous and domain in previous["domains"]:
                continue
            if hosts[source["portal"]] >= 2 or len(entry["new_resources"]) >= 5:
                continue
            if previous is None:
                source["probe"] = {"status": "unchecked"}
                registry["sources"].append(source)
                existing[source["id"]] = source
                previous = source
            previous["domains"].append(domain)
            previous.setdefault("supplement_queries", {})[domain] = term
            entry["new_resources"].append(source["id"])
            hosts[source["portal"]] += 1
    return evidence


def estimate_resource_rows(specs):
    """Count each selected catalog resource once, retaining a provisional scope estimate."""
    eligible = [s for s in specs if s.get("record_basis") == "catalog_rows"]

    def time_filter(spec):
        scope = spec["Ω"]
        field, end = scope.get("time_field"), scope.get("time_end")
        if not (isinstance(field, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", field)
                and isinstance(end, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", end)):
            return None
        return field, end

    keys = list(dict.fromkeys((s["S"][0]["url"], *(time_filter(s) or (None, None))) for s in eligible))

    def count(key):
        url, field, end = key
        params = {"$select": "count(*) AS rows"}
        if field:
            params["$where"] = f"{field} <= '{end}T23:59:59'"
        query = url + "?" + urlencode(params)
        try:
            response = request_json(query)
            value = str(response[0]["rows"])
            if not value.isdecimal():
                raise ValueError("expected a non-negative row count")
            result = {"url": query, "source_rows": int(value)}
            if field:
                result["time_filter"] = {"field": field, "end": end}
            return result
        except (OSError, ValueError, IndexError, KeyError, TypeError) as exc:
            return {"url": query, "error": str(exc)}

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = dict(zip(keys, pool.map(count, keys)))
    for spec in eligible:
        evidence = results[(spec["S"][0]["url"], *(time_filter(spec) or (None, None)))]
        width = spec["w_p"]
        width["row_estimate_basis"] = evidence
        limit = spec["Ω"].get("top_k")
        if "source_rows" not in evidence:
            if limit is None:
                width.update(status="unknown", information=None, planned_rows=None)
            else:
                width.update(status="upper_bound", information=None, planned_rows=limit,
                             information_upper_bound=limit * len(spec["A"]))
            continue
        rows = evidence["source_rows"]
        if limit is not None:
            rows = min(rows, limit)
        width.pop("information_upper_bound", None)
        columns = len(spec["A"])
        width.update(status="estimated", information=rows * columns, planned_rows=rows, columns=columns,
                     given=0, note="按来源原始行数与拟议范围估算，主键、过滤与缺失情况待核实。")
        if evidence.get("time_filter"):
            width["note"] = "按截至截止日的时间筛选后的来源行数与拟议范围估算，主键、过滤与缺失情况待核实。"
