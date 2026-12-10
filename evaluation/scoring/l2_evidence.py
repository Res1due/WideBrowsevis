"""Generic full-data statistics, bounded evidence, and full scene-item comparisons."""
from __future__ import annotations
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
import random
import re
import statistics


def compact(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def numbers(values):
    return [v for v in values if type(v) in (int, float) and math.isfinite(v)]


def distribution(values):
    vals = sorted(numbers(values))
    if not vals:
        return {'count': 0}
    def quantile(p):
        i = (len(vals) - 1) * p; lo = int(i); hi = min(lo + 1, len(vals) - 1)
        return vals[lo] + (vals[hi] - vals[lo]) * (i - lo)
    result = {'count': len(vals), 'sum': sum(vals), 'mean': statistics.mean(vals),
              'std': statistics.pstdev(vals), 'min': vals[0], 'max': vals[-1],
              **{'P' + str(p): quantile(p / 100) for p in (10, 25, 50, 75, 90)}}
    return {k: float(format(v, '.7g')) if isinstance(v, float) else v for k, v in result.items()}


def representatives(rows):
    """Endpoints, quantile positions, numeric extremes, then seeded random rows."""
    if not rows:
        return []
    indices = [0, len(rows) - 1, random.Random(0).randrange(len(rows)), *(round((len(rows) - 1) * p / 10) for p in (5, 2, 8, 1, 9, 3, 7, 4, 6))]
    for col in rows[0]:
        valid = [(i, r.get(col)) for i, r in enumerate(rows) if type(r.get(col)) in (int, float)]
        if valid:
            indices += [min(valid, key=lambda x: x[1])[0], max(valid, key=lambda x: x[1])[0]]
    remaining = list(range(len(rows))); random.Random(0).shuffle(remaining)
    return list(dict.fromkeys(indices + remaining))


def bounded(value, budget):
    """Aim for a local character target; preserve mandatory structure if it cannot fit."""
    value = json.loads(compact(value))
    value['evidence_budget'] = {'limit_chars': budget, 'truncated': False, 'omitted': []}
    meta = value['evidence_budget']
    while True:
        used = len(compact(value))
        if meta.get('used_chars') != used:
            meta['used_chars'] = used
            continue
        if used <= budget:
            return value
        candidates = []
        def visit(node, path):
            if isinstance(node, list):
                if node:
                    if not (path.endswith('/layers') or path in {'/states','/experiments','/frames','/columns'} or path.endswith(('/layer','/vconcat','/hconcat','/concat'))):
                        priority = 100 if path.endswith('/samples') and len(node)>1 else 90 if path.endswith('/examples') and len(node)>1 else 80 if path.endswith('/datum_numeric') and len(node)>1 else 70 if path.endswith('/transforms') else 40 if path.endswith('/samples') else 60
                        candidates.append((priority, len(compact(node)), path, node))
                for i, child in enumerate(node):
                    visit(child, path + '/' + str(i))
            elif isinstance(node, dict):
                for k, child in node.items():
                    if k != 'evidence_budget':
                        visit(child, path + '/' + k.replace('~', '~0').replace('/', '~1'))
        visit(value, '')
        if not candidates:
            return value  # The complete request's token budget is the hard limit.
        _, _, path, items = max(candidates, key=lambda x: x[:2])
        original = len(items); keep = max(0, len(items) // 2)
        selected = representatives([{'index': i} for i in range(original)])[:keep]
        items[:] = [items[i] for i in sorted(selected)]
        row = next((r for r in meta['omitted'] if r['path'] == path), None)
        if row:
            row['displayed'] = keep
        else:
            meta['omitted'].append({'path': path, 'total': original, 'displayed': keep})
        meta['truncated'] = True


def encoded_fields(spec):
    result = []
    def walk(node):
        if isinstance(node, dict):
            for key, val in node.items():
                if key == 'field' and isinstance(val, str): result.append(val)
                elif key not in {'data', 'datasets'}: walk(val)
        elif isinstance(node, list):
            for item in node: walk(item)
    walk(spec)
    return list(dict.fromkeys(result))


def numeric_view(value):
    if type(value) in (int, float):
        return value if math.isfinite(value) else None
    if not isinstance(value,str): return None
    text = value.strip()
    if not re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?',text): return None
    # Leading-zero identifiers retain their identity and get no numeric interpretation.
    if re.match(r'[+-]?0\d',text): return None
    try: number = float(text)
    except (ValueError, OverflowError): return None
    return number if math.isfinite(number) else None


def iso_date(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))?',value):
        return None
    try:
        date = datetime.fromisoformat(value.replace('Z','+00:00'))
        return date.astimezone(timezone.utc) if date.tzinfo else date
    except ValueError: return None


def table_summary(table, spec, budget=6000):
    columns = list(dict.fromkeys(k for r in table for k in r))
    result = {'row_count':len(table),'column_count':len(columns),'columns':[],'groups':[],
              'samples':[],'sampling':{'seed':0,'sampled_rows':0,'total_rows':len(table),'truncated':bool(table)}}
    views, temporal = {}, []
    for col in columns:
        vals = [r.get(col) for r in table]; valid = [v for v in vals if v is not None]
        nums = [numeric_view(v) for v in vals]
        native = numbers(valid)
        kind = 'number' if valid and len(native)==len(valid) else ('boolean' if valid and all(type(v) is bool for v in valid) else 'string' if valid and all(isinstance(v,str) for v in valid) else 'mixed')
        row = {'name':col,'type':kind,'null_count':len(vals)-len(valid),'nunique':len({compact(v) for v in valid})}
        if any(v is not None for v in nums):
            views[col] = nums; row['numeric'] = distribution(nums)
            if kind != 'number':
                row['numeric_parse'] = {'parsed_count':sum(v is not None for v in nums),'failed_count':len(valid)-sum(v is not None for v in nums),'original_type_preserved':True}
        dates = [iso_date(v) for v in vals]
        if any(v is not None for v in dates):
            parsed = [v.isoformat() for v in dates if v is not None]
            row['temporal_parse'] = {'parsed_count':len(parsed),'failed_count':len(valid)-len(parsed),'min':min(parsed),'max':max(parsed),'offset_timestamps':'UTC'}
            for unit,fmt in [('year','%Y'),('year_month','%Y-%m')]:
                temporal.append((col+'.'+unit,[v.strftime(fmt) if v else None for v in dates],True))
        result['columns'].append(row)
    result = bounded(result,budget)
    fields = encoded_fields(spec); order = list(dict.fromkeys(fields+columns))
    value_cols = [c for c in order if c in views][:4]
    for i in representatives(table)[:3]:
        if len(compact(result))+len(compact(table[i]))+80<budget:result['samples'].append(table[i])
    result['sampling']['sampled_rows'] = len(result['samples'])
    queues = []
    # Year counts are compact and filled before optional monthly/category details.
    dimensions = sorted(temporal,key=lambda x:not x[0].endswith('.year')) + [(c,[r.get(c) for r in table],False) for c in order if c in columns]
    for col,keys,is_time in dimensions:
        grouped = defaultdict(list)
        for i,key in enumerate(keys):grouped[compact(key)].append(i)
        if not is_time and len(grouped)>max(2,len(table)*.8) and col not in fields:continue
        rows = [{'key':json.loads(k),'count':len(indices), **({} if is_time else {'num_sums':{v:distribution([views[v][i] for i in indices]).get('sum') for v in value_cols if v!=col}})} for k,indices in sorted(grouped.items())]
        desc = {'field':col,'total_groups':len(rows),'displayed_groups':0,'truncated':True,'values':[]}
        if len(compact(result))+len(compact(desc))+50>budget:continue
        result['groups'].append(desc)
        queue = [rows[i] for i in representatives(rows)]
        if is_time and col.endswith('.year'):
            while queue:
                desc['values'].append(queue.pop(0));desc['displayed_groups']+=1
                if len(compact(result))+50>budget:
                    desc['values'].pop();desc['displayed_groups']-=1;break
            desc['truncated']=desc['displayed_groups']<desc['total_groups']
        else:queues.append((desc,queue))
    while any(q for _,q in queues):
        for desc,queue in queues:
            if not queue:continue
            desc['values'].append(queue.pop(0));desc['displayed_groups']+=1
            desc['truncated']=desc['displayed_groups']<desc['total_groups']
            if len(compact(result))+50>budget:
                desc['values'].pop();desc['displayed_groups']-=1;desc['truncated']=True;queue.clear()
    for i in representatives(table)[len(result['samples']):]:
        result['samples'].append(table[i])
        if len(compact(result))+50>budget:result['samples'].pop();break
    result['sampling'].update(sampled_rows=len(result['samples']),truncated=len(result['samples'])<len(table))
    result['evidence_budget'].update(truncated=any(g['truncated'] for g in result['groups']) or result['sampling']['truncated'],used_chars=len(compact(result)))
    return result


def compare_states(before, after):
    if before.get('error') or after.get('error'):
        return {'status': 'inconclusive', 'error': after.get('error') or before.get('error')}
    changes = []
    for name in sorted(before.get('marks', {}).keys() | after.get('marks', {}).keys()):
        a = before.get('marks', {}).get(name, []); b = after.get('marks', {}).get(name, [])
        identity = lambda r: compact(r['datum'])
        ca, cb = Counter(map(identity, a)), Counter(map(identity, b))
        data_diff = sum((ca - cb).values()) + sum((cb - ca).values())
        visual = lambda r: compact({k: r.get(k) for k in ('geometry', 'tooltip', 'visible', 'scales')})
        ga, gb = defaultdict(Counter), defaultdict(Counter)
        for r in a: ga[identity(r)][visual(r)] += 1
        for r in b: gb[identity(r)][visual(r)] += 1
        visual_diff = sum(min(ca[k], cb[k]) - sum((ga[k] & gb[k]).values()) for k in ca.keys() & cb.keys())
        order_only = data_diff == visual_diff == 0 and [identity(r)+visual(r) for r in a] != [identity(r)+visual(r) for r in b]
        examples = []
        by_key = defaultdict(list)
        for r in b: by_key[identity(r)].append(r)
        for r in a:
            if not gb[identity(r)][visual(r)]:
                sample = lambda x: {k:x[k] for k in ('datum','geometry','tooltip')} if x else None
                examples.append({'before':sample(r),'after':sample(next(iter(by_key[identity(r)]),None))})
                if len(examples) == 2: break
        changes.append({'layer': name, 'before_items': len(a), 'after_items': len(b),
            'data_membership_diff': data_diff, 'visual_encoding_diff': visual_diff,
            'order_only_diff': order_only, 'examples': examples})
    return {'status': 'observed', 'full_comparison_totals':{k:sum(r[k] for r in changes) for k in ('data_membership_diff','visual_encoding_diff','order_only_diff')},
            'comparison': 'Full scene items. Identity uses the entire datum, including derived fields. visual_encoding_diff and order_only_diff compare identical datum identities only; zero is inconclusive when data_membership_diff is nonzero.',
            'layers': [r for r in changes if r['data_membership_diff'] or r['visual_encoding_diff'] or r['order_only_diff']],
            'unchanged_layers': [r['layer'] for r in changes if not (r['data_membership_diff'] or r['visual_encoding_diff'] or r['order_only_diff'])]}


def runtime_profile(observed, spec, budget=24000):
    layers = []
    default = observed['states'][0]
    context_fields = set(encoded_fields(spec))
    stacks = [t for t in observed['transforms'] if t.get('type') == 'stack']
    for name, items in default.get('marks', {}).items():
        definition = observed['definitions'][name]
        local_fields = set(encoded_fields(definition)) | context_fields
        for expression in re.findall(r'"signal":"((?:[^"\\]|\\.)*)"',compact(definition)):
            local_fields.update(re.findall(r'datum\.([A-Za-z_][A-Za-z_0-9]*)',expression))
        local_fields |= set(f for t in stacks for f in t.get('as',[]))
        cols = list(dict.fromkeys(k for r in items for k in r['datum']))
        stats = [{'field':col, **distribution([r['datum'].get(col) for r in items]), 'null_count': sum(r['datum'].get(col) is None for r in items)} for col in cols if col in local_fields and numbers([r['datum'].get(col) for r in items])]
        spans = {}
        for t in stacks:
            fields = t.get('as', [])
            if len(fields) == 2:
                vals = [r['datum'][fields[1]] - r['datum'][fields[0]] for r in items if all(type(r['datum'].get(f)) in (int, float) for f in fields)]
                if vals: spans[' - '.join(reversed(fields))] = distribution(vals)
        tooltips = [r['tooltip'] for r in items if r.get('tooltip') is not None]
        layers.append({'name': name, 'mark': observed['definitions'][name]['type'], 'total_items': len(items),
            'visible_items': sum(r['visible'] for r in items), 'datum_numeric': stats, 'total_numeric_fields':len(stats), 'displayed_numeric_fields':len(stats), 'stack_spans_data_units': spans,
            'scales': list({compact(r['scales']): r['scales'] for r in items}.values()),
            'tooltip_source': 'observed' if tooltips else 'inferred', 'tooltip_observed_items': len(tooltips),
            'tooltip_field_coverage': dict(Counter(k for t in tooltips if isinstance(t,dict) for k in t)),
            'samples': [{**{k:items[i][k] for k in ('geometry','tooltip','visible')},'datum':{k:v for k,v in items[i]['datum'].items() if k in local_fields}} for i in representatives(items)[:4]], 'sampled_items': min(4, len(items)), 'truncated': len(items) > 4})
    def metadata(node):
        if isinstance(node, dict): return {k: metadata(v) for k,v in node.items() if k not in {'data','datasets','$schema','config'}}
        if isinstance(node, list): return [metadata(v) for v in node]
        return node
    profile = bounded({'default_error': default.get('error'), 'layers': layers, 'encoding_metadata': metadata(spec),
        'transforms': observed['transforms'], 'bindings': observed['bindings'], 'selections': observed['selections'],
        'states': [{'id': s['id'], 'request': s['request'], 'diff': compare_states(default, s)} for s in observed['states'][1:]],
        'state_coverage': observed['coverage'], 'ui_untested_notice': True}, budget)
    for layer in profile['layers']:
        layer['displayed_numeric_fields'] = len(layer['datum_numeric'])
        layer['sampled_items'] = len(layer['samples'])
        layer['truncated'] = layer['sampled_items'] < layer['total_items']
    return profile
