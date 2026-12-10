"""Probe candidate scope with aggregate queries and keep the evidence beside the estimate."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import logging
import re
from urllib.parse import urlencode

from discover import request_json


def count_url(source, scope):
    entity = scope["entity_field"]
    measures = scope["measures"]
    fields = [entity, *measures]
    group = scope["group_by"]
    if group:
        fields.append(group)
    if not all(isinstance(f, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", f) for f in fields):
        raise ValueError("字段缺少可用于计数的接口标识")
    select = f"count(*) AS rows, count(distinct {entity}) AS entities"
    if group:
        select += f", count({group}) AS populated, count(distinct {group}) AS groups"
    where = [f"{f} IS NOT NULL" for f in [entity, *measures]]
    if scope["entity_type"] == "Text":
        where.append(f"trim({entity}) != ''")
    return source["url"] + "?" + urlencode({"$select": select, "$where": " AND ".join(where)})


def observe(url, grouped):
    evidence = {"url": url, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        data = request_json(url)
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
            raise ValueError("接口未返回单行汇总")
        counts = {}
        fields = ["rows", "entities"]
        if grouped:
            fields += ["populated", "groups"]
        for f in fields:
            value = str(data[0].get(f, ""))
            if not re.fullmatch("[0-9]+", value):
                raise ValueError(f"计数结果缺少有效的 {f}")
            counts[f] = int(value)
        if counts["entities"] > counts["rows"] or not (
                counts.get("groups", 0) <= counts.get("populated", 0) <= counts["rows"]):
            raise ValueError("汇总计数互相矛盾")
        return {**evidence, **counts}
    except (ValueError, OSError) as exc:
        return {**evidence, "error": str(exc)}


def check_widths(specs):
    """Query each distinct resource/filter once per run, including shared analytical variants."""
    queries = {}
    for spec in specs:
        scope, width = spec["Ω"], spec["w_p"]
        width.update(status="unchecked", editions=[], information=None, given=None, planned_rows=None)
        for key in ("note", "conflicts"):
            width.pop(key, None)
        if not scope["entity_field"]:
            width["note"] = "年度元数据中缺少可共同使用的实体 ID"
            continue
        for source in spec["S"]:
            entry = {"source_id": source["source_id"], "year": source["year"]}
            try:
                entry["url"] = count_url(source, scope)
                queries[entry["url"]] = bool(scope["group_by"])
            except ValueError as exc:
                entry["error"] = str(exc)
            width["editions"].append(entry)
    urls = list(queries)
    logging.getLogger(__name__).info("Checking %d aggregate queries for %d specifications", len(urls), len(specs))
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = dict(zip(urls, pool.map(observe, urls, queries.values())))
    for spec in specs:
        w, scope = spec["w_p"], spec["Ω"]
        conflicts = []
        for entry in w["editions"]:
            if "url" not in entry:
                continue
            entry.update(results[entry["url"]])
            if "rows" not in entry:
                continue
            rows = entry["rows"]
            if rows == 0 or rows != entry["entities"]:
                conflicts.append(f"{entry['year']} 年范围含 {rows} 行和 {entry['entities']} 个不同实体")
            if scope["group_by"] and entry["groups"] == 0:
                conflicts.append(f"{entry['year']} 年分组字段全部为空")
            k = scope["top_k"]
            entry["included"] = min(k, rows) if k else rows
        if scope["group_by"] and w["editions"] and all("groups" in e for e in w["editions"]):
            if all(e["groups"] + int(e["populated"] < e["rows"]) < 2 for e in w["editions"]):
                conflicts.append("所有年度均少于两个可比较分组")
        if conflicts:
            w.update(status="scope_conflict", conflicts=conflicts)
        elif w["editions"] and all("included" in e for e in w["editions"]):
            rows = sum(e["included"] for e in w["editions"])
            given = rows * len(w["given_fields"])
            w.update(status="counted", planned_rows=rows, given=given, information=rows * w["columns"] - given)
        elif w["editions"]:
            w["status"] = "incomplete"
