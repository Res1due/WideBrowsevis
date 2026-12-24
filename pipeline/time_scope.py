"""Temporal scope control shared by discovery, specification mining and expansion.

The data cutoff is configured by ``mining.last_year``. Publication, download and
access dates are not data periods; entity rosters, classifications, certifications
and parameter update dates are. Heuristics only flag explicit violations and leave
unresolved coverage for human review.
"""

import re

YEAR = r"(?:19|20)\d{2}"
DATE = rf"{YEAR}-\d{{2}}-\d{{2}}"
PUBLICATION_ZH = r"(?:发布|出版|上传|下载|访问|获取|抓取|冻结|快照|更新|印发)"
PUBLICATION_EN = (
    r"(?:published?|released?|uploaded?|downloaded?|accessed?|retrieved?|"
    r"captured?|frozen|issued|printed?)"
)
DYNAMIC = re.compile(r"动态|持续更新|实时|滚动|最新(?:数据|记录|版本|结果)|continuously\s+updated|dynamic|ongoing|rolling|real[- ]time|live\s+data|latest\s+(?:data|records?|values?|version)", re.I)
EDITION_LABEL = re.compile(
    rf"({YEAR})\s*[–—−\-~/]\s*(?:{YEAR}|\d{{2}})\s*(?:学年|年度)?\s*"
    r"(?:版|版本|报告|刊物|edition|report|common\s+data\s+set|cds|publication)", re.I)
RANGE = re.compile(rf"(?<!\d)({YEAR})\s*[–—−\-~/至到]\s*(?:({YEAR})|(\d{{2}}))(?!\d)")
LIMIT = re.compile(
    rf"(?:不晚于|截至|截止到?|限定(?:至|到|为)?|限制(?:至|到|为)?|仅保留|只保留|仅纳入|只纳入|"
    rf"仅选(?:至|到|为)?|只选(?:至|到|为)?|筛选(?:至|到|为)?|保留(?:至|到|为)?|"
    rf"纳入(?:至|到|为)?|只取|仅取|不迟于|until|through|up\s+to|no\s+later\s+than)\s*"
    rf"({YEAR})", re.I)


def cutoff_year(config):
    """Return the configured data cutoff year from a settings/mining object."""
    value = (config or {}).get("last_year")
    if type(value) is not int:
        raise ValueError("mining.last_year must be an integer cutoff year")
    return value


def cutoff_date(last_year):
    return f"{last_year}-12-31"


def _ranges(text):
    for match in RANGE.finditer(text):
        start = int(match.group(1))
        if match.group(2):
            end = int(match.group(2))
        else:
            end = int(match.group(1)[:2]) * 100 + int(match.group(3))
            if end < start:
                end += 100
        yield start, end, match


def _strip_edition_labels(text):
    return EDITION_LABEL.sub(lambda match: match.group(1), text)


def _strip_publication_years(text, cutoff):
    kept = []
    for clause in re.split(r"[。；;!\n]+", text):
        if not any(int(year) <= cutoff for year in re.findall(rf"(?<!\d)({YEAR})(?!\d)", clause)):
            kept.append(clause)
            continue
        clause = re.sub(
            rf"(?<!\d){YEAR}(?!\d)\s*年?(?:\s*\d{{1,2}}\s*月)?\s*{PUBLICATION_ZH}", "", clause)
        clause = re.sub(rf"{PUBLICATION_ZH}(?:于|在)?\s*(?<!\d){YEAR}(?!\d)", "", clause)
        clause = re.sub(
            rf"(?<!\d){YEAR}(?!\d)(?=\s*(?:report|publication|release|edition|issue)\b)", "", clause, flags=re.I)
        clause = re.sub(
            rf"\b{PUBLICATION_EN}\b[\s,:-]*(?:in|on|at|during)?[\s,:-]*\b{YEAR}\b", "", clause, flags=re.I)
        clause = re.sub(
            rf"\b{YEAR}\b[\s,:-]*(?:published|released|issued|uploaded|downloaded|captured|printed)\b",
            "", clause, flags=re.I)
        kept.append(clause)
    return "。".join(kept)


def _strip_coverage(text):
    text = re.sub(
        rf"(?:存在|覆盖|包含|提供|收录|全表|数据|记录|有)[^。；;，,]{{0,8}}?(?<!\d){YEAR}(?!\d)", "", text)
    text = re.sub(rf"(?<!\d){YEAR}(?!\d)\s*年?\s*(?:记录|数据|行|records|rows)", "", text)
    return text


def review(text, last_year):
    """Classify explicit temporal scope text as pass, exceed or pending."""
    cutoff = int(last_year)
    raw = " ".join(part for part in (text if isinstance(text, (list, tuple)) else [text]) if part)
    clean = _strip_edition_labels(raw)
    clean = _strip_publication_years(clean, cutoff)
    limit_years = [int(match.group(1)) for match in LIMIT.finditer(clean)]
    limited = bool(limit_years) and max(limit_years) <= cutoff
    if limited:
        clean = _strip_coverage(clean)
    dates = [int(value[:4]) for value in re.findall(rf"(?<!\d){DATE}(?!\d)", clean)]
    clean = re.sub(rf"(?<!\d){DATE}(?!\d)", " ", clean)
    found = list(dates)
    for start, end, _ in _ranges(clean):
        found.append(max(start, end))
    literal = {int(year) for year in re.findall(rf"(?<!\d)({YEAR})(?!\d)", clean)}
    found.extend(sorted(literal))
    beyond = sorted({year for year in found if year > cutoff})
    if beyond:
        return {"status": "exceed", "cutoff": cutoff_date(cutoff), "years": beyond,
                "reason": f"时间范围含 {', '.join(map(str, beyond))}，晚于 {cutoff}-12-31"}
    if not literal and not found:
        if DYNAMIC.search(raw) or not re.search(r"历史|历年|归档|archive|historical|固定|fixed", raw, re.I):
            return {"status": "pending", "cutoff": cutoff_date(cutoff), "years": [],
                    "reason": "未能确定数据实际覆盖时间"}
    if DYNAMIC.search(raw) and not limited:
        return {"status": "pending", "cutoff": cutoff_date(cutoff), "years": sorted(literal),
                "reason": "动态来源缺乏可复现的历史范围或筛选条件"}
    return {"status": "pass", "cutoff": cutoff_date(cutoff), "years": sorted(literal, reverse=True)}


def scope_text(item, fields=("scope", "grain", "selection", "entities", "period")):
    """Collect temporal text from a Ω or expanded scope mapping."""
    if not isinstance(item, dict):
        return ""
    return " ".join(str(item.get(key)) for key in fields if item.get(key))


def check(item, last_year, fields=("scope", "grain", "selection", "entities", "period")):
    return review(scope_text(item, fields=fields), last_year)
