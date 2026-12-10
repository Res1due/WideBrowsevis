"""Sequential batches with submitted artifacts and score CSVs as the only deliverables."""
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

from . import common, config as configuration, contracts, pipeline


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


def discover_cases(config, count):
    """Select exactly count cases, in case ID order, before any paid requests."""
    if type(count) is not int or count <= 0:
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
    if len(files) < count:
        raise common.SetupError(f'Requested {count} cases but cases_root contains only {len(files)}')
    selected = files[:count]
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
    """Do not publish requests, reference assets, diagnostics or partial Agent work."""
    destination.mkdir(parents=True, exist_ok=True)
    submission_file = work / 'submission.json'
    if submission_file.is_file():
        submission = common.strict_json(submission_file.read_text(encoding='utf-8'))
        common.save_json(destination / 'data_table.json', submission['data_table'])
        (destination / 'viz_code.py').write_text(common.redact(submission['viz_code']), encoding='utf-8')
        common.save_json(destination / 'extraction_log.json', submission['extraction_log'])
    else:
        for name in ('data_table.json', 'viz_code.py', 'extraction_log.json'):
            source = work / name
            if source.is_file():
                shutil.copyfile(source, destination / name)
    for name in ('chart.html', 'chart.png'):
        source = work / 'generated' / name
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
        cases = discover_cases(config, args.batch)
    except (common.SetupError, OSError, ValueError) as exc:
        print(common.redact(str(exc)), file=sys.stderr, flush=True)
        return 2

    output = pipeline.new_run_directory()
    model_name = re.sub(r'[^A-Za-z0-9._-]+', '_', args.model).strip('._-') or 'model'
    summary = output / f'{model_name}_{args.mode}_scores.csv'
    means = output / f'{model_name}_all_summary.csv' if args.mode == 'all' else None
    jobs = []
    for mode in modes:
        for case_file in cases:
            job = copy.copy(args)
            job.mode, job.case = mode, case_file
            jobs.append(job)
    rows = [summary_row(job, job.case.parent.name, {'status': 'not_run'}) for job in jobs]

    def write_outputs():
        _write_summary(summary, rows)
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
                with _quiet():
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
            if means is None:
                try:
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
