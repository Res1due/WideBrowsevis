"""Public case and submission validation; no gold-dependent completeness checks."""
from __future__ import annotations
import ast
import json
from . import common


def load_case_description(path=None):
    description = common.strict_json((path or common.CASE / 'case.json').read_text(encoding='utf-8'))
    if not isinstance(description, dict) or set(description) != {'id', 'query', 'language', 'attributes'}:
        raise common.SetupError('case.json must contain id, query, language, attributes only')
    if not isinstance(description['id'], str) or not description['id'].strip():
        raise common.SetupError('case.json id must be a nonempty string')
    query = description.get('query')
    if not isinstance(query, str) or not query.strip():
        raise common.SetupError('case.json query must be a nonempty string')
    if not isinstance(description['language'], str) or not description['language'].strip():
        raise common.SetupError('case.json language must be a nonempty string')
    validate_attributes(description['attributes'])
    # The adapted generation template uses id/query/attributes; language labels the instance.
    return description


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
    if not isinstance(value, dict) or set(value) != {'viz_code', 'data_table', 'extraction_log'}:
        raise common.SubmissionError('Expected exactly viz_code, data_table, extraction_log')
    if not isinstance(value['viz_code'], str) or not value['viz_code'].strip():
        raise common.SubmissionError('viz_code must be a nonempty string')
    rows = value['data_table']
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) and r for r in rows):
        raise common.SubmissionError('data_table must be a nonempty list of nonempty row objects')
    if not all(isinstance(k, str) and (v is None or type(v) in (str, int, float, bool))
               for r in rows for k, v in r.items()):
        raise common.SubmissionError('Table cells must be JSON scalar values')
    log = value['extraction_log']
    if not isinstance(log, dict) or not isinstance(log.get('source_urls'), list) or not all(isinstance(u, str) for u in log['source_urls']):
        raise common.SubmissionError('extraction_log.source_urls must be a list of strings')
    try:
        json.dumps(value, allow_nan=False)
        tree = ast.parse(value['viz_code'])
    except (ValueError, SyntaxError) as exc:
        raise common.SubmissionError('Non-finite table values or Python syntax error: ' + str(exc)) from exc
    # A contract check, not the security boundary. Docker provides isolation.
    network = {'requests', 'urllib', 'http', 'httpx', 'socket', 'aiohttp', 'ftplib'}
    for node in ast.walk(tree):
        modules = [a.name for a in node.names] if isinstance(node, ast.Import) else ([node.module or ''] if isinstance(node, ast.ImportFrom) else [])
        if any(m.split('.')[0] in network for m in modules):
            raise common.SubmissionError('viz_code imports a network library')
    if not any(isinstance(n, ast.Name) and n.id == 'df' and isinstance(n.ctx, ast.Load) for n in ast.walk(tree)):
        raise common.SubmissionError('viz_code must use injected df')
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
