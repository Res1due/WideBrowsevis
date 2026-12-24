"""Check the aggregate scope of a catalog draft, or the top-K ordering of a historical draft."""

import argparse
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
from urllib.parse import urlencode

from candidates import estimate_resource_rows
from discover import request_json
from run import read, read_registry, save
from time_scope import check as check_time_scope
from width import check_widths


def time_filter(scope, last_year):
    field, end = scope.get("time_field"), scope.get("time_end")
    if not field:
        return None
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(field)):
        raise ValueError("Unsupported Socrata field identifier")
    end = end or f"{last_year}-12-31"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(end)):
        raise ValueError("Invalid temporal cutoff")
    return field, str(end)


def check(spec, registry, last_year=2024):
    temporal = check_time_scope(spec.get("Ω", {}), last_year)
    if spec.get("record_basis") == "catalog_rows":
        refreshed = {**spec, "w_p": spec["w_p"].copy()}
        estimate_resource_rows([refreshed])
        width = refreshed["w_p"]
        available = "source_rows" in width["row_estimate_basis"]
        return {"kind": "row_estimate", "passed": available and temporal["status"] != "exceed",
                "w_p": width, "temporal": temporal}
    if "entity_field" in spec["Ω"]:
        refreshed = {**spec, "w_p": spec["w_p"].copy()}
        check_widths([refreshed])
        width = refreshed["w_p"]
        return {"checks": width["editions"], "passed": width["status"] == "counted" and temporal["status"] != "exceed",
                "w_p": width, "temporal": temporal}
    by_id = {s["id"]: s for s in registry["sources"]}
    keys = spec["Ω"]["order_by"]
    k = spec["Ω"]["top_k"]
    if not keys or not all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", f) for f in keys):
        raise ValueError("Unsupported Socrata field identifier")
    where = [f"{f} IS NOT NULL" for f in keys]
    selected_time = time_filter(spec["Ω"], last_year)
    if selected_time:
        where.append(f"{selected_time[0]} <= '{selected_time[1]}T23:59:59'")
    query = urlencode({"$select": ",".join(keys),
                       "$where": " AND ".join(where),
                       "$order": ",".join(f"{f} DESC" for f in keys), "$limit": k})
    checks = []
    for entry in spec["S"]:
        url = by_id[entry["source_id"]]["data_url"] + "?" + query
        item = dict(entry, url=url)
        try:
            rows = request_json(url)
            if not isinstance(rows, list):
                raise ValueError("Expected rows from the publisher")
            values = [tuple(Decimal(str(r[f])) for f in keys) for r in rows]
            if not all(n.is_finite() for tup in values for n in tup):
                raise ValueError("Non-finite measure")
            item.update(rows=len(rows), ordered=values == sorted(values, reverse=True),
                        first=rows[0] if rows else None, last=rows[-1] if rows else None)
            item["passed"] = item["ordered"] and len(rows) == k
        except (OSError, KeyError, TypeError, ValueError, InvalidOperation) as exc:
            item.update(passed=False, error=str(exc))
        checks.append(item)
    return {"checks": checks, "passed": bool(checks) and all(x["passed"] for x in checks)
            and temporal["status"] != "exceed", "temporal": temporal}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("specs", type=Path)
    parser.add_argument("id")
    args = parser.parse_args()
    bundle = read(args.specs)
    spec = next((s for s in bundle["specifications"] + bundle.get("screened_out", []) if s["id"] == args.id), None)
    if spec is None:
        parser.error(f"Unknown specification: {args.id}")
    if spec.get("route") == "web":
        parser.error("Web drafts require manual review of the linked resource and scope.")
    registry = None
    if spec.get("record_basis") != "catalog_rows":
        registry = read_registry(args.specs.resolve().parents[1] / "registry" / bundle["registry_file"])
        if registry["run_id"] != bundle["registry_run_id"]:
            parser.error("Registry run ID mismatch")
    last_year = 2024
    settings = args.specs.resolve().parents[1] / "config" / "settings.json"
    if settings.is_file():
        last_year = read(settings).get("mining", {}).get("last_year", 2024)
    report = check(spec, registry, last_year)
    path = save("checks", {"specs_run_id": bundle["run_id"], "registry_run_id": bundle["registry_run_id"],
                           "spec_id": args.id, **report})
    label = "Row estimate available" if report.get("kind") == "row_estimate" else "Passed"
    print(f"{label}: {report['passed']} -> {path}")
    raise SystemExit(0 if report["passed"] else 1)
