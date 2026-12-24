"""Mine reviewable specifications offline from the saved registry."""

import re
from collections import defaultdict
from itertools import combinations

# Numeric columns whose names carry one of these tokens read as measures.
MEASURE_TOKENS = {
    "amount", "score", "distance", "duration", "count", "kwh", "tons", "cost", "sales",
    "value", "price", "rate", "ratio", "percent", "total", "sum", "average", "avg", "mean",
    "median", "population", "revenue", "emissions", "energy", "usage", "area", "size",
    "length", "width", "height", "depth", "volume", "weight", "capacity", "speed",
    "temperature", "income", "salary", "fee", "tax", "expenses", "expenditure", "debt",
    "acres", "miles", "gallons", "passengers", "trips",
}
IDENTIFIER_TOKENS = {
    "id", "code", "number", "year", "month", "day", "date", "time", "lat", "lon", "long",
    "latitude", "longitude", "x", "y", "zip", "fips", "block", "lot", "borough", "bin",
    "index", "rank", "order", "page", "row", "key", "uid", "objectid", "globalid",
    "county", "state", "tract", "census",
}
NONADDITIVE_TOKENS = {"score", "rate", "ratio", "percent", "percentage", "average", "avg",
                      "mean", "median", "temperature", "index", "intensity", "density"}
# Text columns with these tokens are free text, not group keys.
DIMENSION_JUNK = {
    "url", "link", "http", "description", "note", "comment", "summary", "embed",
    "image", "photo", "document", "pdf", "file",
}

def edition(title):
    title = re.sub(r"\b(?:fy|fiscal\s+year)\s*", " ", title, flags=re.I)
    years = re.findall(r"\b(?:19|20)\d{2}\b", title)
    open_ended = re.search(r"\b(since|beginning|present|ongoing|onwards?)\b", title, re.I)
    if (len(years) != 1 or open_ended or
            re.search(r"\d{4}\s*[-–/]\s*(?:\d{2}\b|current\b|\)|$)", title, re.I)):
        return None
    family = " ".join(re.findall(r"\w+", title.replace(years[0], " ").casefold()))
    return (family, int(years[0])) if family else None


def numeric_measures(source, preferred=None):
    """Numeric measure fields: an explicit preferred list wins, else name heuristics."""
    numeric = {f for f, m in source["columns"].items() if m["type"] == "Number"}
    if preferred is not None:
        return [f for f in dict.fromkeys(preferred) if f in numeric]
    kept = []
    for field in sorted(numeric):
        tokens = set(re.findall(r"[a-z0-9]+", field.casefold()))
        if tokens & IDENTIFIER_TOKENS:
            continue
        if tokens & MEASURE_TOKENS:
            kept.append(field)
    return kept[:4]


def dimensions(source):
    """Candidate group-by keys (text columns), capped so combinations stay small."""
    grouping = {"type", "category", "sector", "group", "status", "class", "city", "region",
                "district", "state", "borough", "industry", "fuel", "mode", "gender"}
    return sorted(f for f, meta in source.get("dimensions", {}).items()
                  if grouping.intersection(f.split("_"))
                  and "id" not in re.findall("[a-z0-9]+", (f + " " + meta["label"]).lower()))[:3]


def entity_field(entries):
    """Prefer a documented publisher identifier with a consistent name, type and label."""
    common = None
    for _, source in entries:
        metadata = {**source["columns"], **source.get("dimensions", {})}
        ids = {(field, m["type"], m["label"]) for field, m in metadata.items()
               if "id" in re.findall(r"[a-z0-9]+", (field + " " + m["label"]).lower())
               and field.lower() not in {"row_id", "objectid", "globalid"}}
        common = ids if common is None else common & ids
    return min(common) if common else (None, None, None)


def _proposal(domain, family, entries, k, category, chart, analysis, measures, group_by, attributes,
              last_year=2024):
    entity, entity_type, label = entity_field(entries)
    ranked = category == "ranking"
    attrs = {"edition_year": "出版年度", **({entity: label} if entity else {}), **attributes}
    key_rule = f"{entity} 非空，出版年度与该字段共同标识一行" if entity else "实体标识字段待核实"
    selection = f"{key_rule}。"
    if measures:
        selection += f"指标 {', '.join(measures)} 均须有值。"
    if ranked:
        selection += f"逐年按 {measures[0]} 降序取最多 {k} 行，同值按实体标识升序。"
    if group_by:
        selection += f"{group_by} 缺失记为未报告组。"
    return {
        "review_status": "pending", "route": "catalog", "domain": domain, "series": family,
        "source_support": "endpoint_readable",
        "S": [{"year": y, "source_id": s["id"], "url": s["data_url"], "title": s["title"]}
              for y, s in entries],
        "Ω": {"scope": f"{entries[0][0]}–{entries[-1][0]} 年各年度发布资源中的符合条件的记录",
              "years": [y for y, _ in entries], "grain": "每个年度每个实体一行",
              "row_key": ["edition_year", entity] if entity else [], "entity_field": entity,
              "entity_type": entity_type, "measures": measures, "top_k": k if ranked else None,
              "order_by": measures if ranked else [], "group_by": group_by, "selection": selection,
              "time_end": f"{last_year}-12-31"},
        "A": attrs, "f": analysis, "χ": chart, "c_p": category,
        "w_p": {"status": "unchecked", "information": None,
                "source_breadth": len({s["data_url"] for _, s in entries}),
                "planned_rows": None, "columns": len(attrs), "given": None,
                "given_fields": ["edition_year"], "required_fields": [f for f in attrs if f != "edition_year"],
                "source_basis": "计划使用的不同年度资源 URL", "editions": []},
        "verification_needed": ["核对实体标识含义、统计期、指标单位和缺失码",
                                f"确认年度统计期不晚于 {last_year} 年，跨年度来源仅保留符合时间要求的记录",
                                "核实可覆盖多个年度的汇总资源及其字段口径"]
                               + (["确认指标可加、非负且年度合计大于零"] if category == "composition" and measures else []),
    }


def _spans(records, minimum, fields):
    # A shared machine field name alone cannot establish comparable semantics.
    span, previous = [], None
    for year, source in records:
        metadata = {**source["columns"], **source.get("dimensions", {})}
        signature = tuple((metadata[f]["type"], " ".join(metadata[f]["label"].casefold().split()))
                          for f in fields)
        if span and (year != span[-1][0] + 1 or signature != previous):
            if len(span) >= minimum:
                yield span
            span = []
        span.append((year, source))
        previous = signature
    if len(span) >= minimum:
        yield span


def additive_candidate(source, field):
    text = f"{field} {source['columns'][field]['label']}".casefold()
    return not set(re.findall(r"[a-z0-9]+", text)) & NONADDITIVE_TOKENS


def mine(registry, config):
    start, end, k = (config[n] for n in ("first_year", "last_year", "records_per_edition"))
    minimum = config.get("min_editions", 2)
    if not all(type(i) is int for i in (start, end, k, minimum)) or start > end or k < 1 or minimum < 2:
        raise ValueError("Configure integer years in ascending order, records_per_edition >= 1 and min_editions >= 2.")
    families = defaultdict(lambda: defaultdict(list))
    source_screening = []
    for source in registry["sources"]:
        parsed = edition(source["title"])
        if parsed and start <= parsed[1] <= end:
            family, year = parsed
            for domain in source["domains"]:
                families[domain, source["portal"], family][year].append(source)
        else:
            source_screening.append({"source_id": source["id"], "title": source["title"],
                                     "reason": "outside_year_range" if parsed else "no_single_edition_year"})

    specs, screening = [], []
    for (domain, host, family), by_year in sorted(families.items()):
        preferred = registry["domains"][domain].get("preferred_measures")
        pairs, singles, grouped = defaultdict(list), defaultdict(list), defaultdict(list)
        categorical = defaultdict(list)
        editions = []
        for year, sources in sorted(by_year.items()):
            source = sources[0]
            fields = numeric_measures(source, preferred)
            dims = dimensions(source)
            if len(sources) > 1:
                status = "ambiguous_edition"
            elif source["probe"]["status"] != "readable":
                status = "unavailable_edition"
            elif not fields and dims and entity_field([(year, source)])[0]:
                status = "usable_categorical_metadata"
                for dim in dims:
                    categorical[dim].append((year, source))
            elif not fields:
                status = "insufficient_numeric_measures"
            else:
                status = "usable_metadata"
                for pair in combinations(fields, 2):
                    pairs[pair].append((year, source))
                for measure in fields:
                    singles[measure].append((year, source))
                for dim in dims:
                    for measure in fields:
                        grouped[(dim, measure)].append((year, source))
            editions.append({"year": year, "source_ids": [s["id"] for s in sources],
                             "status": status, "numeric_measures": fields, "dimensions": dims})
        before = len(specs)

        for (a, b), records in sorted(pairs.items()):
            for span in _spans(records, minimum, (a, b)):
                last = span[-1][1]
                attrs = {a: last["columns"][a]["label"], b: last["columns"][b]["label"]}
                specs.append(_proposal(domain, family, span, k, "correlation", "分面散点图",
                                       f"逐年比较同一实体的 {a} 与 {b} 之间的关联。", [a, b], None, attrs, end))
        for measure, records in sorted(singles.items()):
            for span in _spans(records, minimum, (measure,)):
                last = span[-1][1]
                attrs = {measure: last["columns"][measure]["label"]}
                for category, chart, operation in (
                    ("ranking", "棒棒糖图", f"比较每年按 {measure} 排序的前 {k} 个实体，列出实体及其指标。"),
                    ("distribution", "箱线图", f"比较各年度全部入选实体的 {measure} 分布。"),
                    ("trend", "折线图", f"比较各年度全部入选实体的 {measure} 中位数。"),
                ):
                    if category != "trend" or len(span) >= 3:
                        specs.append(_proposal(domain, family, span, k, category, chart, operation,
                                               [measure], None, attrs, end))
        for (dim, measure), records in sorted(grouped.items()):
            for span in _spans(records, minimum, (dim, measure)):
                last = span[-1][1]
                attrs = {dim: last["dimensions"][dim]["label"],
                         measure: last["columns"][measure]["label"]}
                if additive_candidate(last, measure):
                    specs.append(_proposal(domain, family, span, k, "composition", "堆叠条形图",
                                           f"逐年按 {dim} 分组汇总入选记录的 {measure}，以该年全部入选记录的合计为分母计算占比，画 100% 堆叠条形图。",
                                           [measure], dim, attrs, end))
                specs.append(_proposal(domain, family, span, k, "comparison", "分组条形图",
                                       f"按 {dim} 分组，比较各年度入选记录的 {measure} 中位数，画分组条形图。",
                                       [measure], dim, attrs, end))
        for dim, records in sorted(categorical.items()):
            for span in _spans(records, minimum, (dim,)):
                attrs = {dim: span[-1][1]["dimensions"][dim]["label"]}
                task = _proposal(domain, family, span, k, "composition", "堆叠条形图",
                                 f"逐年按 {dim} 统计入选记录数，以该年所有入选记录为分母比较各组占比。",
                                 [], dim, attrs, end)
                task["Ω"]["grain"] = "每个年度的每条有业务标识的来源记录一行"
                specs.append(task)
        screening.append({"domain": domain, "series": family, "portal": host, "editions": editions,
                          "proposals": len(specs) - before,
                          "screen_reason": ("" if len(specs) > before else
                                            f"未找到连续至少 {minimum} 年、可读取且字段一致的指标或可分组的业务记录")})
    for i, spec in enumerate(specs, 1):
        spec["id"] = f"spec_{i:03d}"
    return {"review_notes": [
        "逐版核对来源覆盖、字段定义、单位和缺失码，判断指标是否可比。目录搜索有条数上限。版间缺口和异常列在 series_screening 与来源库。",
        "按规范逐年检查有效行数与实体标识唯一性。排名限于每年前 K 个实体，其余分析覆盖符合条件的完整范围。",
        "候选宽度记录已核查的记录数及计划使用的年度资源。实际参考路径在后续参考数据构建时核定。",
    ], "specifications": specs, "series_screening": screening, "source_screening": source_screening}


def screen(specs, screening):
    """Screen planned breadth; passing metadata checks is not human verification."""
    if not all(type(screening[n]) is int and screening[n] >= 0
               for n in ("min_information", "min_source_breadth")):
        raise ValueError("Screening thresholds must be non-negative integers.")
    kept, rejected = [], []
    for spec in specs:
        w = spec["w_p"]
        reasons = []
        reasons.extend(w.get("conflicts", []))
        if w["information"] is not None and w["information"] < screening["min_information"]:
            reasons.append(f"information {w['information']}<{screening['min_information']}")
        if w["source_breadth"] < screening["min_source_breadth"]:
            reasons.append(f"source_breadth {w['source_breadth']}<{screening['min_source_breadth']}")
        if reasons:
            rejected.append(dict(spec, screen_status="rejected", screen_reason="; ".join(reasons)))
        else:
            status = "passed_scope_check" if w["status"] == "counted" else "needs_review"
            kept.append(dict(spec, screen_status=status))
    return kept, rejected
