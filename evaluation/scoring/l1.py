"""L1 factual scoring: entity matching, target values and accepted sources."""
from __future__ import annotations
from collections import Counter
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import unicodedata
import re
import urllib.parse
from .. import common
from ._shared import multiset_f1


def normalized_row(row):
    result = {}
    for key, value in row.items():
        name = common.normalize_name(key)
        if name in result:
            raise common.SubmissionError('Ambiguous columns after format normalization: ' + name)
        result[name] = value
    return result


def missing(value):
    return value is None or (isinstance(value, str) and value.strip().upper() in {'NA', 'N/A', 'NULL', ''})


def rounded(value, places):
    if missing(value) or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            return None
        return number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return None


def canonical_url(url):
    try:
        p = urllib.parse.urlsplit(url)
        if p.scheme.lower() not in {'https', 'http'} or not p.hostname or p.username or p.password:
            return None
        port = p.port
        host = p.hostname.lower()
        if port and (p.scheme.lower(), port) not in {('http', 80), ('https', 443)}:
            host += ':' + str(port)
        query = urllib.parse.urlencode(sorted(urllib.parse.parse_qsl(p.query, keep_blank_values=True)))
        return urllib.parse.urlunsplit((p.scheme.lower(), host, p.path or '/', query, ''))
    except ValueError:
        return None


def accepted_source_urls(urls):
    if not isinstance(urls, list) or not urls or not all(isinstance(u, str) for u in urls):
        raise common.SetupError('gold/accepted_sources.json must be a nonempty array of URL strings')
    normalized = {canonical_url(url) for url in urls}
    if None in normalized:
        raise common.SetupError('gold/accepted_sources.json contains an invalid HTTP(S) URL')
    return normalized


def l1_rules(policy):
    columns = policy.get('columns', policy.get('business_columns', list(policy.get('business_fields', {}))))
    settings = policy.get('l1', {})
    keys = settings.get('row_key', [])
    numeric = settings.get('numeric_columns', {i['column']: i['decimals'] for i in policy.get('indicators', [])})
    text = settings.get('text_columns', [])
    boolean = settings.get('boolean_columns', [])
    if not isinstance(columns, list) or not columns or any(not isinstance(c, str) for c in columns):
        raise common.SetupError('L1 needs business columns from case.json attributes')
    if not isinstance(keys, list) or not keys or any(k not in columns for k in keys):
        raise common.SetupError('L1 needs l1.row_key within the business columns')
    if not isinstance(numeric, dict) or any(type(p) is not int or not 0 <= p <= 12 for p in numeric.values()):
        raise common.SetupError('l1.numeric_columns must map column names to decimal places (0..12)')
    if not isinstance(text, list) or not isinstance(boolean, list):
        raise common.SetupError('l1.text_columns and l1.boolean_columns must be lists')
    fields = list(numeric) + text + boolean
    if not fields or len(set(fields)) != len(fields) or any(c not in columns for c in fields):
        raise common.SetupError('L1 comparison fields must be unique business columns')
    return columns, keys, numeric, text, boolean


def score_l1(submission, gold, policy, accepted_sources):
    allowed = accepted_source_urls(accepted_sources)
    expected_columns, keys, numeric, text, boolean = l1_rules(policy)
    rows = [normalized_row(r) for r in submission['data_table']]
    columns = set().union(*(set(r) for r in rows))

    def entity_key(row):
        if any(missing(row.get(k)) or isinstance(row.get(k), (bool, list, dict)) for k in keys):
            return None
        values = [re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', str(row[k])).strip()).casefold() for k in keys]
        # Preserve the existing economy report's uppercase ISO3 identifiers.
        return tuple(v.upper() if k == 'iso3' else v for k, v in zip(keys, values))

    def label(key):
        return key[0] if keys == ['iso3'] else dict(zip(keys, key))

    counts = Counter(key for r in rows if (key := entity_key(r)) is not None)
    # Duplicated entities cannot compete for the most favorable cell values.
    aligned = {entity_key(r): r for r in rows if entity_key(r) is not None and counts[entity_key(r)] == 1}
    expected_keys = [entity_key(r) for r in gold]
    if None in expected_keys or len(set(expected_keys)) != len(gold):
        raise common.SetupError('Reference table has missing or duplicate L1 row keys')
    predicted_entities, expected_entities = set(counts), set(expected_keys)
    matched = total = na_matched = na_total = 0
    typed = {kind: {'correct': 0, 'total': 0} for kind in ['numeric', 'text', 'boolean']}
    differences = []
    fields = [(c, 'numeric') for c in numeric] + [(c, 'text') for c in text] + [(c, 'boolean') for c in boolean]
    for row, key in zip(gold, expected_keys):
        other = aligned.get(key, {})
        for col, kind in fields:
            actual, expected = other.get(col), row[col]
            if missing(expected):
                # Reference NA is itself the expected answer: the submission must leave
                # the cell empty in an accepted missing form. The presence check keeps
                # omitted rows/columns from earning NA credit.
                na_total += 1
                equal = col in other and missing(actual)
                na_matched += int(equal)
            else:
                typed[kind]['total'] += 1
                if kind == 'numeric':
                    equal = rounded(actual, numeric[col]) == rounded(expected, numeric[col])
                elif kind == 'boolean':
                    equal = type(actual) is bool and actual == expected
                else:
                    # Literal text/date matching: no translation, aliases or semantic judge.
                    clean = lambda v: re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', v).strip())
                    equal = isinstance(actual, str) and clean(actual) == clean(expected)
                typed[kind]['correct'] += int(equal)
            total += 1
            matched += int(equal)
            if not equal:
                diff = {'entity': dict(zip(keys, key)), 'column': col, 'reference': expected,
                        'submitted': actual, 'reason': 'na_mismatch' if missing(expected) else 'missing_or_different',
                        'revision_review': 'unverified; frozen-reference mismatch is not proof of a factual error'}
                if keys == ['iso3']:
                    diff['iso3'] = row['iso3']
                differences.append(diff)
    hits = [u for u in submission['extraction_log']['source_urls'] if canonical_url(u) in allowed]
    accuracy = 'value_accuracy' if text or boolean else 'numeric_accuracy'
    dimensions = {'entity_match': multiset_f1(expected_entities, predicted_entities),
                  accuracy: matched / total if total else 0.0,
                  'evidence_coverage': float(bool(hits))}
    weights = {'entity_match': .40, accuracy: .50, 'evidence_coverage': .10}
    result = {'score': 100 * sum(dimensions[name] * weight for name, weight in weights.items()),
              'dimensions': dimensions, 'weights': weights,
              'row_key': keys, 'accuracy_metric': accuracy, 'value_correct': matched, 'value_total': total,
              'na_correct': na_matched, 'na_total': na_total,
              'na_consistency': na_matched / na_total if na_total else None,
              'duplicate_entities': [label(k) for k, n in sorted(counts.items()) if n > 1],
              'rows_without_key': sum(entity_key(r) is None for r in rows),
              'missing_entities': [label(k) for k in sorted(expected_entities - predicted_entities)],
              'extra_entities': [label(k) for k in sorted(predicted_entities - expected_entities)],
              'missing_columns': sorted(set(expected_columns) - columns), 'evidence_hits': hits,
              'differences': differences, 'reference_mode': 'frozen; differences require manual revision review'}
    for kind, counts in typed.items():
        result[kind + '_correct'], result[kind + '_total'] = counts['correct'], counts['total']
    if keys == ['iso3']:
        result['duplicate_iso3'] = result['duplicate_entities']
    return result
