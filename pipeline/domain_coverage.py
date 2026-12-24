"""Validate hidden domain labels and print the current domain × category matrix."""

from collections import Counter
import json
from pathlib import Path
import re

from web_spec import CATEGORIES


def coverage(cases, domains):
    if (not isinstance(domains, list) or not domains
            or not all(isinstance(d, str) and d.strip() == d and d for d in domains)
            or len(domains) != len(set(domains))):
        raise ValueError("Expected distinct domain names in domains.json")
    counts = {name: Counter() for name in domains}
    for folder in sorted(cases.glob("case_*")):
        if not folder.is_dir():
            continue
        public = json.loads((folder / "case.json").read_text(encoding="utf-8"))
        policy = json.loads((folder / "gold/policy.json").read_text(encoding="utf-8"))
        if (not re.fullmatch(r"case_[0-9]{3}", folder.name) or public.get("id") != folder.name
                or policy.get("case_id", folder.name) != folder.name):
            raise ValueError(f"{folder.name}: inconsistent case ID")
        if "domain" in public:
            raise ValueError(f"{folder.name}: domain must stay in gold/policy.json")
        domain = policy.get("domain")
        if not isinstance(domain, dict) or domain.get("primary") not in domains:
            raise ValueError(f"{folder.name}: missing or unknown domain.primary")
        primary, secondary = domain["primary"], domain.get("secondary")
        if (not isinstance(secondary, list) or any(d not in domains for d in secondary)
                or primary in secondary or len(secondary) != len(set(secondary))):
            raise ValueError(f"{folder.name}: invalid domain.secondary")
        category = policy.get("category", {}).get("primary")
        if category not in CATEGORIES:
            raise ValueError(f"{folder.name}: missing or unknown category.primary")
        counts[primary][category] += 1
    if not any(counts.values()):
        raise ValueError(f"No cases found in {cases}")
    return counts


def matrix(counts):
    yield "| Domain | " + " | ".join(CATEGORIES) + " | Total |"
    yield "|---|" + "---:|" * (len(CATEGORIES) + 1)
    totals = sum(counts.values(), Counter())
    for name, row in [*counts.items(), ("Total", totals)]:
        yield f"| {name} | " + " | ".join(str(row[c]) for c in CATEGORIES) + f" | {sum(row.values())} |"


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    names = json.loads((root / "config/domains.json").read_text(encoding="utf-8"))
    print("\n".join(matrix(coverage(root.parent / "cases", names))))
