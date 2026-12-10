"""CLI for source discovery and deterministic task specification mining."""

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError

from candidates import catalog_drafts, estimate_resource_rows, prioritize, scope_key, supplement_catalog
from discover import discover
from expand import MIN_SLOTS, expand_specs, expansion_report
from mine import mine, screen
from report import report, summary
from web_spec import draft_web_specs, import_web_drafts
from width import check_widths

ROOT = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(folder, data, run_id=None):
    run_id = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = ROOT / "result" / folder / f"{run_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps({"run_id": run_id, **data}, ensure_ascii=False, indent=2)
    with path.open("x", encoding="utf-8") as output:
        output.write(content + "\n")
    return path


def read_registry(path):
    index = read(path)
    if "sources" in index:  # Older runs kept mining inputs inline.
        return index
    metadata = path.resolve().parents[1] / "metadata" / path.name
    if not metadata.is_file():
        raise ValueError(f"Missing offline mining metadata: {metadata}")
    data = read(metadata)
    if data["run_id"] != index["run_id"]:
        raise ValueError("Registry and metadata run IDs differ.")
    return data


def save_specs(folder, data):
    data = {**data, "summary": summary(data)}
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    preview_text = report({"run_id": run_id, **data})
    path = save(folder, data, run_id)
    preview = path.with_suffix(".md")
    with preview.open("x", encoding="utf-8") as output:
        output.write(preview_text)
    stats = data["summary"]
    print(f"Task specs: {stats['candidates']} candidates, {stats['screened_out']} screened out")
    print(f"JSON: {path}\nReview: {preview}")
    return path


def collect_drafts(registry, index, domains, settings, budget, supplement, web_drafts):
    drafts = catalog_drafts(registry, domains, settings["mining"])
    start = {d: len({scope_key(s) for s in drafts if s["domain"] == d}) for d in domains}
    searches, rejected = [], []
    if supplement:
        for domain in domains:
            if start[domain] < budget:
                terms = settings.get("supplement_queries", {}).get(domain, [domain])
                searches.extend(supplement_catalog(registry, domain, terms, settings["catalog"]))
        drafts = catalog_drafts(registry, domains, settings["mining"])
    if web_drafts:
        for domain in domains:
            if len({scope_key(s) for s in drafts if s["domain"] == domain}) >= budget:
                continue
            try:
                web = draft_web_specs([domain], settings, index.get("websites", {}))
            except (OSError, ValueError) as exc:
                rejected.append({"domain": domain, "screen_reason": str(exc)})
                continue
            drafts.extend(web["specifications"])
            rejected.extend(web["screened_out"])
    chosen = prioritize(drafts, domains, budget)
    for i, spec in enumerate(chosen + rejected, 1):
        spec["id"] = f"spec_{i:03d}"
    return {"specifications": chosen, "screened_out": rejected, "requested_domains": domains,
            "quota_per_domain": budget, "initial_scopes": start, "supplement_searches": searches,
            "discovery_errors": registry.get("catalog_errors", []) + registry.get("web_errors", []),
            "review_notes": ["所有规范待人工核验，生成预算用于组织首阅。",
                             "统计期、字段含义、接口覆盖及连接假设可在人工筛选时核查。"]}


def save_expansion(bundle, settings):
    template = (ROOT / "expand_spec_prompt.md").read_text(encoding="utf-8")
    result = expand_specs(bundle["specifications"], settings["llm"], template)
    data = {"specs_run_id": bundle["run_id"], "model": settings["llm"]["model"], **result}
    preview = expansion_report(data)
    path = save("instance_drafts", data)
    with path.with_suffix(".md").open("x", encoding="utf-8") as output:
        output.write(preview)
    stats = result["summary"]
    print(f"Instance drafts: {stats['single']} single, {stats['combined']} combined, {stats['rejected']} rejected")
    print(f"JSON: {path}\nReview: {path.with_suffix('.md')}")
    if not result["candidates"]:
        raise ValueError(f"No instance drafts met the {MIN_SLOTS}-slot requirement. See {path}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action")
    live = commands.add_parser("run", help="discover sources and mine draft specifications")
    commands.add_parser("registry", help="only discover sources")
    specs = commands.add_parser("specs", help="mine from a saved registry")
    specs.add_argument("registry", type=Path)
    specs.add_argument("--check-width", action="store_true", help="run the annual-series feasibility workflow")
    expansion = commands.add_parser("expand", help="expand all specs from a saved run into candidate instances")
    expansion.add_argument("specs", type=Path)
    for command in (live, specs):
        command.add_argument("--expand", action="store_true", help="expand mined specs into instance drafts with an LLM")
        command.add_argument("--domain", action="append", help="limit mining to a named domain; repeatable")
        command.add_argument("--per-domain", type=int, help="candidate budget per domain")
        command.add_argument("--supplement", action="store_true", help="search the catalog for topics with few scopes")
        command.add_argument("--web-drafts", action="store_true", help="draft from saved website leads with an LLM")
        command.add_argument("--estimate-rows", action="store_true", help="count selected catalog resources once")
    web = commands.add_parser("webspecs", help="LLM-drafted task specs from website leads (not final queries)")
    inputs = web.add_mutually_exclusive_group()
    inputs.add_argument("--from-drafts", type=Path, help="normalize historical web drafts offline")
    inputs.add_argument("--registry", type=Path, help="reuse saved website leads instead of searching again")
    args = parser.parse_args(argv)
    settings = read(ROOT / "config/settings.json")
    if args.action == "expand":
        save_expansion(read(args.specs), settings)
        return
    if args.action == "webspecs":
        if args.from_drafts:
            save_specs("web_specs", import_web_drafts(read(args.from_drafts)))
            return
        websites, provenance = None, {}
        if args.registry:
            index = read(args.registry)
            websites = index["websites"]
            names = list(websites)
            provenance = {"registry_run_id": index["run_id"], "registry_file": args.registry.name}
        else:
            domains = read(ROOT / "config/domains.json")
            names = [d["name"] if isinstance(d, dict) else d for d in domains]
        result = draft_web_specs(names, settings, websites)
        save_specs("web_specs", {"domains": names, "llm_model": settings["llm"]["model"],
                                 **provenance, **result})
        if not result["specifications"]:
            raise ValueError("No valid task specs were drafted; see screened_out in the saved output.")
        return
    if args.action == "specs":
        path = args.registry
    else:
        domains = read(ROOT / "config/domains.json")
        index, data = discover(domains, settings)
        metadata = save("metadata", data)
        path = save("registry", index, metadata.stem)
        print(f"Websites: {path}", flush=True)
        if args.action == "registry":
            return
    registry = read_registry(path)
    if not getattr(args, "check_width", False):
        domains = getattr(args, "domain", None) or list(registry["domains"])
        domains = list(dict.fromkeys(domains))
        unknown = [d for d in domains if d not in registry["domains"]]
        if unknown:
            parser.error(f"Unknown domain: {', '.join(unknown)}")
        budget = getattr(args, "per_domain", None)
        if budget is None:
            budget = settings["mining"].get("quota_per_domain", 30)
        if budget < 1:
            parser.error("--per-domain must be positive")
        result = collect_drafts(registry, read(path), domains, settings, budget,
                                getattr(args, "supplement", False), getattr(args, "web_drafts", False))
        if getattr(args, "estimate_rows", False):
            estimate_resource_rows(result["specifications"])
        saved = save_specs("specs", {"registry_run_id": registry["run_id"], "registry_file": path.name, **result})
        if getattr(args, "expand", False):
            save_expansion(read(saved), settings)
        return
    if args.domain or args.per_domain is not None or args.supplement or args.web_drafts or args.estimate_rows or args.expand:
        parser.error("--check-width uses the annual-series workflow without draft options")
    result = mine(registry, settings["mining"])
    if registry.get("catalog_errors"):
        result["catalog_errors"] = registry["catalog_errors"]
        result["review_notes"].append("部分目录检索失败，涉及的检索词与错误保存在 catalog_errors。")
    check_widths(result["specifications"])
    kept, rejected = screen(result["specifications"], settings["screening"])
    save_specs("specs", {"registry_run_id": registry["run_id"], "registry_file": path.name,
                         "mining_settings": settings["mining"], "screening": settings["screening"],
                         **result, "screened_out": rejected, "specifications": kept})
    if not kept:
        raise ValueError("No specification retained. See source_screening, series_screening and screened_out for reasons.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        main()
    except HTTPError as exc:
        sys.exit(f"HTTP {exc.code} for {exc.url}. Check service access and balance.")
    except (ValueError, OSError, KeyError) as exc:
        sys.exit(str(exc))
