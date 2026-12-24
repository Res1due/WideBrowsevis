"""Sequential batch evaluation with score and usage CSVs."""
from __future__ import annotations

import contextlib
import copy
import csv
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

from . import common, config as configuration, contracts, pipeline, usage


SUMMARY_COLUMNS = [
    'case_id', 'provider', 'model', 'mode', 'status', 'completion', 'overall',
    'L1', 'L1_entity_match', 'L1_accuracy_metric', 'L1_value_accuracy', 'L1_source_hit',
    'L2', 'L2_status', 'L2_interaction_required', 'L2_structure', 'L2_data_fidelity', 'L2_interaction',
    'L3', *('L3_' + name for name in common.L3_MAX), 'error',
]
MODES = ['no_browse', 'search', 'agent']
MEAN_COLUMNS = ['overall', 'L1', 'L1_entity_match', 'L1_value_accuracy', 'L1_source_hit',
                'L2', 'L2_structure', 'L2_data_fidelity', 'L2_interaction',
                'L3', *('L3_' + name for name in common.L3_MAX)]
MEANS_HEADER = ['provider', 'model', 'mode', 'cases', 'scored', 'completion_rate', *MEAN_COLUMNS]


def discover_cases(config, count=None, *, last=None, cases=None):
    """Select requested cases in case ID order before any paid requests."""
    if sum(value is not None for value in (count, last, cases)) != 1:
        raise common.SetupError('Select exactly one of --batch, --last or --cases')
    size = count if count is not None else last
    if size is not None and (type(size) is not int or size <= 0):
        raise common.SetupError('Batch case count must be a positive integer')
    value = config.get('cases_root', 'cases')
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise common.SetupError('cases_root must be a nonempty directory path')
    root = Path(value).expanduser()
    root = (root if root.is_absolute() else common.ROOT / root).resolve()
    if not root.is_dir():
        raise common.SetupError('cases_root is not a directory: ' + str(root))
    files = []
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or not (folder.name.startswith('case_') or (folder / 'case.json').is_file()):
            continue
        if not re.fullmatch(r'case_\d{3}', folder.name):
            raise common.SetupError('Case directory must use case_NNN: ' + str(folder))
        path = folder / 'case.json'
        if not path.is_file():
            raise common.SetupError('Missing case.json: ' + str(folder))
        files.append(path)
    if cases is not None:
        wanted = set()
        for part in cases.split(','):
            match = re.fullmatch(r'(?:case_)?(\d{1,3})(?:-(?:case_)?(\d{1,3}))?', part.strip())
            if not match:
                raise common.SetupError('Invalid case selector: ' + part)
            first = int(match.group(1))
            end = int(match.group(2) or first)
            if first < 1 or end < first:
                raise common.SetupError('Invalid case range: ' + part)
            wanted.update(f'case_{number:03d}' for number in range(first, end + 1))
        missing = wanted - {path.parent.name for path in files}
        if missing:
            raise common.SetupError('Cases not found: ' + ', '.join(sorted(missing)))
        selected = [path for path in files if path.parent.name in wanted]
    else:
        if len(files) < size:
            raise common.SetupError(f'Requested {size} cases but cases_root contains only {len(files)}')
        selected = files[-last:] if last is not None else files[:count]
    for path in selected:
        description = contracts.load_case_description(path)
        if description['id'] != path.parent.name:
            raise common.SetupError('case.json ID must match directory name: ' + str(path))
    return selected


def _score(value, scale=1):
    return round(value * scale, 6) if type(value) in (int, float) and math.isfinite(value) else None


def summary_row(args, case_id, scores, error=''):
    row = dict.fromkeys(SUMMARY_COLUMNS)
    row.update(case_id=case_id, provider=args.provider, model=args.model, mode=args.mode,
               status=scores.get('status'), completion=scores.get('completion'),
               overall=_score(scores.get('overall')), error=common.redact(error))
    for name in ('L1', 'L2', 'L3'):
        layer = scores.get(name) or {}
        row[name] = _score(layer.get('score'))
    l1 = scores.get('L1') or {}
    dimensions = l1.get('dimensions', {})
    accuracy = l1.get('accuracy_metric') or ('value_accuracy' if 'value_accuracy' in dimensions else 'numeric_accuracy')
    row.update(L1_accuracy_metric=accuracy if l1 else None,
               L1_entity_match=_score(dimensions.get('entity_match'), 100),
               L1_value_accuracy=_score(dimensions.get(accuracy), 100),
               L1_source_hit=_score(dimensions.get('evidence_coverage'), 100))
    l2 = scores.get('L2') or {}
    row.update(L2_status=l2.get('status'), L2_interaction_required=l2.get('interaction_required_by_query'))
    for name in ('structure', 'data_fidelity', 'interaction'):
        row['L2_' + name] = _score((l2.get(name) or {}).get('score'), 100)
    criteria = (scores.get('L3') or {}).get('criteria', {})
    for name, maximum in common.L3_MAX.items():
        criterion = criteria.get(name) or {}
        row['L3_' + name] = _score(criterion.get('score'), 100 / maximum)
    if not error and l2.get('error'):
        row['error'] = common.redact(str(l2['error']))
    return row


def _mean(values):
    return round(sum(values) / len(values), 6) if values else None


def mode_means(rows):
    """One row per mode; completion failures score zero, unscored runs are left out."""
    result = []
    for mode in dict.fromkeys(row['mode'] for row in rows):
        group = [row for row in rows if row['mode'] == mode]
        scored = [row for row in group if row['status'] in ('complete', 'completion_failed')]
        mean = {'provider': group[0]['provider'], 'model': group[0]['model'], 'mode': mode,
                'cases': len(group), 'scored': len(scored),
                'completion_rate': _mean([100 * (row['status'] == 'complete') for row in scored])}
        for column in MEAN_COLUMNS:
            # Interaction only applies to interactive tasks, which is unknown for failed submissions.
            values = [0 if row['status'] == 'completion_failed' and column != 'L2_interaction' else row[column]
                      for row in scored]
            mean[column] = _mean([value for value in values if value is not None])
        result.append(mean)
    return result


def _write_summary(path, rows, columns=SUMMARY_COLUMNS):
    temporary = path.with_suffix('.csv.tmp')
    with temporary.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: common.redact(value) if isinstance(value, str) else value
                             for key, value in row.items()})
    temporary.replace(path)


def _export_artifacts(work, destination):
    """Export only the essential submitted outputs, rendered charts, and concise scores."""
    destination.mkdir(parents=True, exist_ok=True)
    for name in ('data_table.json', 'chart_code.py', 'sources.json', 'chart.html', 'chart.png', 'scores.json', 'error.json'):
        source = work / name
        if source.is_file():
            shutil.copyfile(source, destination / name)


@contextlib.contextmanager
def _quiet():
    """Hide per-case prints and spawned Agent child output during batch runs."""
    sys.stdout.flush()
    sys.stderr.flush()
    saved = os.dup(1), os.dup(2)
    try:
        with open(os.devnull, 'w', encoding='utf-8') as sink, \
                contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            os.dup2(sink.fileno(), 1)
            os.dup2(sink.fileno(), 2)
            yield
    finally:
        for fd, original in zip((1, 2), saved):
            os.dup2(original, fd)
            os.close(original)


def run(args):
    modes = MODES if args.mode == 'all' else [args.mode]
    try:
        configuration.load_environment()
        config = configuration.load_config()
        for mode in modes:
            configuration.resolve_models(args.provider, args.model, mode, config=config)
        cases = discover_cases(config, args.batch, last=args.last, cases=args.cases)
    except (common.SetupError, OSError, ValueError) as exc:
        print(common.redact(str(exc)), file=sys.stderr, flush=True)
        return 2

    output = pipeline.new_run_directory()
    model_name = re.sub(r'[^A-Za-z0-9._-]+', '_', args.model).strip('._-') or 'model'
    summary = output / f'{model_name}_{args.mode}_scores.csv'
    means = output / f'{model_name}_all_summary.csv' if args.mode == 'all' else None
    usage_rows = []
    usage_path = output / f'{model_name}_{args.mode}_usage.csv'
    costs_path = output / f'{model_name}_{args.mode}_costs.csv'
    jobs = []
    for mode in modes:
        for case_file in cases:
            job = copy.copy(args)
            job.mode, job.case = mode, case_file
            jobs.append(job)
    rows = [summary_row(job, job.case.parent.name, {'status': 'not_run'}) for job in jobs]

    def write_outputs():
        _write_summary(summary, rows)
        _write_summary(usage_path, usage_rows, ['case_id', 'mode', 'stage', 'provider', 'model', *usage.FIELDS])
        _write_summary(costs_path, usage.summarize(usage_rows), ['mode', 'stage', *usage.FIELDS])
        if means:
            _write_summary(means, mode_means(rows), MEANS_HEADER)

    write_outputs()
    exit_code = 0
    with tempfile.TemporaryDirectory(prefix='widebrowse-batch-') as temporary:
        for index, current in enumerate(jobs):
            case_id = current.case.parent.name
            work = Path(temporary) / current.mode / case_id
            work.mkdir(parents=True)
            print(f'[{index + 1}/{len(jobs)}] {case_id} ({current.mode})', flush=True)
            scores, metadata = {}, {}
            error = ''
            interrupted = False
            try:
                journal = work.with_suffix('.jsonl')
                with usage.track(journal), _quiet():
                    scores, metadata = pipeline.run_case(current, work)
                error_file = work / 'error.json'
                if error_file.is_file():
                    error = common.strict_json(error_file.read_text(encoding='utf-8')).get('message', '')
            except KeyboardInterrupt:
                try:
                    scores = common.strict_json((work / 'scores.json').read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    scores = {}
                scores.update(status='interrupted', overall=None)
                error = 'Interrupted by user'
                interrupted = True
            except (common.SetupError, common.APIError, OSError, ValueError) as exc:
                scores = {'status': 'evaluation_incomplete'}
                error = str(exc)
                if common.is_billing_error(exc):
                    metadata['stop_reason'] = 'billing_exhausted'
            usage_rows.extend(usage.case_rows(journal, case_id, current.mode))
            if means is None:
                try:
                    if interrupted:
                        common.save_json(work / 'scores.json', scores)
                    _export_artifacts(work, output / case_id)
                except (OSError, ValueError, KeyError) as exc:
                    error = (error + '; ' if error else '') + 'Could not export generated artifacts: ' + str(exc)
                    scores.update(status='interrupted' if interrupted else 'evaluation_incomplete', overall=None)
            rows[index] = summary_row(current, case_id, scores, error)
            status = scores.get('status')
            if status == 'completion_failed':
                exit_code = max(exit_code, 1)
            elif status != 'complete':
                exit_code = 2
            stopped = interrupted or metadata.get('stop_reason') == 'billing_exhausted'
            if stopped:
                reason = 'Interrupted by user' if interrupted else f'Stopped after billing exhaustion in {case_id} ({current.mode})'
                for pending in rows[index + 1:]:
                    pending['error'] = reason
            write_outputs()
            if stopped:
                exit_code = 130 if interrupted else 2
                break
            shutil.rmtree(work)
    print('Results:', output, flush=True)
    return exit_code
