"""Public case and submission validation; no gold-dependent completeness checks."""
from __future__ import annotations
import ast
import json
from pathlib import Path
import re
from . import common


CASE_ID_PATTERN = re.compile(r'case_\d{3}')


def validate_case_description(description, *, source='cases.json'):
    if not isinstance(description, dict) or set(description) != {'id', 'query', 'language', 'attributes'}:
        raise common.SetupError(f'{source} entries must contain id, query, language, attributes only')
    case_id = description['id']
    if not isinstance(case_id, str) or not CASE_ID_PATTERN.fullmatch(case_id):
        raise common.SetupError(f'{source} id must use case_NNN: {case_id!r}')
    query = description.get('query')
    if not isinstance(query, str) or not query.strip():
        raise common.SetupError(f'{source} query must be a nonempty string: {case_id}')
    if not isinstance(description['language'], str) or not description['language'].strip():
        raise common.SetupError(f'{source} language must be a nonempty string: {case_id}')
    validate_attributes(description['attributes'])
    # The adapted generation template uses id/query/attributes; language labels the instance.
    return description


def load_cases(cases_file=None):
    path = Path(cases_file) if cases_file is not None else common.CASES_FILE
    if not path.is_file():
        raise common.SetupError('Missing cases file: ' + str(path))
    try:
        items = common.strict_json(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise common.SetupError(f'Invalid cases file ({path}): {exc}') from exc
    if not isinstance(items, list) or not items:
        raise common.SetupError('cases file must be a nonempty JSON array: ' + str(path))
    catalog = {}
    for entry in items:
        description = validate_case_description(entry, source=str(path))
        case_id = description['id']
        if case_id in catalog:
            raise common.SetupError(f'Duplicate case ID in {path}: {case_id}')
        catalog[case_id] = description
    return dict(sorted(catalog.items()))


def load_case_description(case_id=None, *, cases_file=None):
    target_id = common.CASE_ID if case_id is None else str(case_id)
    if not CASE_ID_PATTERN.fullmatch(target_id):
        raise common.SetupError('Case ID must use case_NNN: ' + target_id)
    path = Path(cases_file) if cases_file is not None else common.CASES_FILE
    catalog = load_cases(path)
    if target_id not in catalog:
        raise common.SetupError(f'Case not found in {path}: {target_id}')
    return catalog[target_id]


def validate_attributes(attributes):
    if not isinstance(attributes, dict) or not attributes:
        raise common.SetupError('case.json attributes must be a nonempty object mapping field names to descriptions')
    for name, description in attributes.items():
        if not isinstance(name, str) or not name.strip() or name != name.strip():
            raise common.SetupError('Attribute field names must be nonempty strings without surrounding whitespace')
        if not isinstance(description, str) or not description.strip():
            raise common.SetupError('Attribute descriptions must be nonempty strings: ' + name)
    if len({common.normalize_name(name) for name in attributes}) != len(attributes):
        raise common.SetupError('Attribute field names collide after column-name normalization')


def validate_submission(value):
    if not isinstance(value, dict) or set(value) != {'chart_code', 'data_table', 'sources'}:
        raise common.SubmissionError('Expected exactly chart_code, data_table, sources')
    if not isinstance(value['chart_code'], str) or not value['chart_code'].strip():
        raise common.SubmissionError('chart_code must be a nonempty string')
    rows = value['data_table']
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) and r for r in rows):
        raise common.SubmissionError('data_table must be a nonempty list of nonempty row objects')
    if not all(isinstance(k, str) and (v is None or type(v) in (str, int, float, bool))
               for r in rows for k, v in r.items()):
        raise common.SubmissionError('Table cells must be JSON scalar values')
    sources = value['sources']
    if not isinstance(sources, list) or not all(isinstance(u, str) for u in sources):
        raise common.SubmissionError('sources must be a list of strings')
    try:
        json.dumps(value, allow_nan=False)
        tree = ast.parse(value['chart_code'])
    except (ValueError, SyntaxError) as exc:
        raise common.SubmissionError('Non-finite table values or Python syntax error: ' + str(exc)) from exc
    # A contract check, not the security boundary. Docker provides isolation.
    network = {'requests', 'urllib', 'http', 'httpx', 'socket', 'aiohttp', 'ftplib'}
    for node in ast.walk(tree):
        modules = [a.name for a in node.names] if isinstance(node, ast.Import) else ([node.module or ''] if isinstance(node, ast.ImportFrom) else [])
        if any(m.split('.')[0] in network for m in modules):
            raise common.SubmissionError('chart_code imports a network library')
    if not any(isinstance(n, ast.Name) and n.id == 'df' and isinstance(n.ctx, ast.Load) for n in ast.walk(tree)):
        raise common.SubmissionError('chart_code must use injected df')
    return value


def no_external_data(value):
    if isinstance(value, dict):
        if 'url' in value:
            raise common.SubmissionError('External URL in chart specification is forbidden in offline rendering')
        for child in value.values():
            no_external_data(child)
    elif isinstance(value, list):
        for child in value:
            no_external_data(child)
