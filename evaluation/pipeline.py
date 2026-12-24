"""One-case generation/evaluation pipeline and whole-run retry supervision."""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from . import common, config as configuration, contracts, scoring
from .generation import agent, native as generation
from .execution import rendering


def new_run_directory():
    run = common.ROOT / 'runs' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:6])
    run.mkdir(parents=True)
    return run


def run_case(args, run):
    """Execute one case, retaining the existing retry rules in a caller-owned directory."""
    run.mkdir(parents=True, exist_ok=True)
    case_id = str(args.case)
    attempt = 1
    while True:
        scores, metadata = run_once(args, run, case_id, attempt=attempt)
        max_retries = metadata.get('retry', {}).get('max_retries', 0)
        if (metadata.get('retryable') is False or
                scores['status'] not in {'completion_failed', 'evaluation_incomplete'} or attempt > max_retries):
            break
        print(f'Attempt {attempt} failed ({scores["status"]}); retrying {attempt}/{max_retries} '
              'from scratch in the same run directory, overwriting previous files.', flush=True)
        # run_once returns only after Agent processes/containers have been shut down.
        # This is the newly allocated run, never a path supplied by the user.
        shutil.rmtree(run)
        run.mkdir()
        attempt += 1
    return scores, metadata


def run(args):
    run = new_run_directory()
    print('Run directory:', run, flush=True)
    scores, metadata = run_case(args, run)
    if (run / 'error.json').is_file():
        print(common.strict_json((run / 'error.json').read_text())['message'], file=sys.stderr, flush=True)
    print(json.dumps({'status': scores['status'], 'overall': scores['overall'], 'results': str(run)}, ensure_ascii=False), flush=True)
    if args.mode == 'agent' and not args.submission and scores['status'] == 'completion_failed':
        return 1
    return 0 if scores['status'] in {'complete', 'completion_failed'} else 2


def _compact_l1(l1):
    return {
        'score': l1['score'],
        'dimensions': l1['dimensions'],
        'weights': l1['weights'],
        'accuracy_metric': l1['accuracy_metric'],
        'value_correct': l1['value_correct'],
        'value_total': l1['value_total'],
        'na_correct': l1['na_correct'],
        'na_total': l1['na_total'],
        'evidence_hits': l1['evidence_hits'],
    }


def run_once(args, run, case_id, *, attempt):
    """One complete attempt; retries are supervised outside the scoring pipeline."""
    metadata = {'case_id': case_id, 'started_at': datetime.now(timezone.utc).isoformat(),
                'submission_mode': 'file' if args.submission else {'search': 'native_search', 'no_browse': 'no_browse', 'agent': 'tool_calling_agent'}[args.mode],
                'generation_mode': None if args.submission else args.mode}
    scores = {'case_id': case_id, 'provider': args.provider, 'model': args.model,
              'mode': None if args.submission else args.mode,
              'status': 'running', 'completion': None, 'overall': None,
              'L1': None, 'L2': None, 'L3': None}
    phase = 'setup'
    with tempfile.TemporaryDirectory(prefix='widevis-run-') as temp:
        scratch = Path(temp)
        try:
            configuration.load_environment()
            config = configuration.load_config()
            cases_file, reference_dir = configuration.resolve_route(config)
            metadata['cases_file'] = str(cases_file)
            metadata['reference_root'] = str(reference_dir)
            description = contracts.load_case_description(case_id, cases_file=cases_file)
            case = reference_dir / description['id']
            metadata['case_id'] = description['id']
            scores['case_id'] = description['id']
            data_rules = load_data_rules(case, description)
            scoring.l1_rules(data_rules)
            accepted_sources = common.strict_json((case / 'gold/accepted_sources.json').read_text())
            scoring.accepted_source_urls(accepted_sources)
            for relative in ['gold/gold_table.json', 'gold/chart.py']:
                if not (case / relative).is_file():
                    raise common.SetupError('Missing case reference file: ' + str(case / relative))
            agent_limits = None
            if args.mode == 'agent' and not args.submission:
                agent_limits = configuration.resolve_limits(config, max_steps=args.agent_max_steps, timeout=args.agent_timeout)
                metadata['retry'] = {'attempt': attempt, 'retries_used': attempt - 1,
                                     'max_retries': agent_limits['run_max_retries']}
            models = configuration.resolve_models(args.provider, args.model, args.mode, config=config)
            provider = models['generation_provider']
            scores['provider'] = provider
            scores['model'] = models['generation_model']
            generation_keys = [] if args.submission else [
                configuration.resolve_model_config(config, provider, models['generation_model'])['api_key_env']]
            judge_key = configuration.resolve_model_config(config, 'openai', config['judge_model'])['api_key_env']
            for key in set([judge_key] + generation_keys):
                if not os.getenv(key):
                    raise common.SetupError(key + ' is unset in this process. Export it here or use the project .env.')
            rendering.check_docker(config['docker_image'])
            if args.mode == 'agent' and not args.submission:
                agent.preflight(config, provider=provider, model=models['generation_model'], max_steps=agent_limits['max_steps'], timeout=agent_limits['timeout_seconds'])
            phase = 'submission'
            if args.submission:
                try:
                    submission = common.strict_json(args.submission.read_text(encoding='utf-8'))
                except ValueError as exc:
                    raise common.SubmissionError('Submission is not valid strict JSON') from exc
            elif args.mode == 'agent':
                submission = agent.generate_submission(description, provider=provider, model=models['generation_model'],
                    output=scratch, config=config,
                    max_steps=agent_limits['max_steps'], timeout=agent_limits['timeout_seconds'])
            else:
                submission = generation.generate_submission(description, provider=provider, model=models['generation_model'],
                                                            output=scratch, config=config, mode=args.mode)
            contracts.validate_submission(submission)
            common.save_json(run / 'data_table.json', submission['data_table'])
            (run / 'chart_code.py').write_text(common.redact(submission['chart_code']), encoding='utf-8')
            common.save_json(run / 'sources.json', submission['sources'])
            print('Rendering submitted code inside offline Docker...', flush=True)
            generated_dir = scratch / 'generated'
            generated = rendering.render(submission['chart_code'], submission['data_table'], generated_dir, image=config['docker_image'])
            for name in ('chart.html', 'chart.png'):
                src = generated_dir / name
                if src.is_file():
                    shutil.copyfile(src, run / name)
            scores['completion'] = True
            phase = 'reference'
            gold = common.strict_json((case / 'gold/gold_table.json').read_text())
            reference_dir = scratch / 'reference'
            rendering.render((case / 'gold/chart.py').read_text(), gold, reference_dir, image=config['docker_image'])
            phase = 'scoring'
            scores['L1'] = _compact_l1(scoring.score_l1(submission, gold, data_rules, accepted_sources))
            print('Scoring L2 from offline runtime evidence (one GPT judgment)...', flush=True)
            scores['L2'] = scoring.score_l2(description, submission['data_table'], generated, code=submission['chart_code'], config=config)
            common.save_json(run / 'scores.json', scores)
            phase = 'judge'
            print('Comparing reference image and generated image with GPT...', flush=True)
            scores['L3'] = scoring.judge(config['judge_model'], reference_dir / 'chart.png', run / 'chart.png', query=description['query'], config=config)
            if all(scores[k]['score'] is not None for k in ['L1', 'L2', 'L3']):
                scores['overall'] = sum(scores[k]['score'] for k in ['L1', 'L2', 'L3']) / 3
                scores['status'] = 'complete'
            else:
                scores['status'] = 'evaluation_incomplete'
        except common.SubmissionError as exc:
            if phase == 'submission':
                scores.update(status='completion_failed', completion=False, overall=0)
            else:
                scores['status'] = 'evaluation_incomplete'
            common.save_json(run / 'error.json', {'phase': phase, 'type': type(exc).__name__, 'message': str(exc)})
        except (common.SetupError, common.APIError, OSError, ValueError, subprocess.SubprocessError) as exc:
            scores['status'] = 'setup_blocked' if phase == 'setup' else 'evaluation_incomplete'
            error = {'phase': phase, 'type': type(exc).__name__, 'message': str(exc)}
            if common.is_billing_error(exc):
                metadata.update(retryable=False, stop_reason='billing_exhausted')
                error.update(retryable=False, stop_reason='billing_exhausted')
            common.save_json(run / 'error.json', error)
        finally:
            if scores['status'] == 'evaluation_incomplete' and phase != 'submission':
                metadata['retryable'] = False
            metadata['finished_at'] = datetime.now(timezone.utc).isoformat()
            metadata['phase'] = phase
            agent_folder = scratch / 'agent'
            if scores['status'] != 'complete' and agent_folder.is_dir():
                diagnostics = run / 'agent_diagnostics'
                diagnostics.mkdir(exist_ok=True)
                for name in ('status.json', 'usage.json', 'events.jsonl'):
                    source = agent_folder / name
                    if source.is_file():
                        if name == 'events.jsonl':
                            from collections import deque
                            with source.open() as stream:
                                (diagnostics / name).write_text(''.join(deque(stream, maxlen=20)))
                        else:
                            shutil.copyfile(source, diagnostics / name)
                for suffix in ('_request.json', '_response.json'):
                    files = sorted(agent_folder.glob('model_*' + suffix))
                    if files:
                        shutil.copyfile(files[-1], diagnostics / ('last' + suffix))
            common.save_json(run / 'scores.json', scores)
    return scores, metadata


def load_data_rules(case_dir, description):
    policy = common.strict_json((Path(case_dir) / 'gold/policy.json').read_text())
    # L1 author metadata stays independent of visualization evaluation.
    return {**policy, 'columns': list(description['attributes'])}


def reevaluate_l2(run, case_id=None):
    """Re-run L2 from saved submission artifacts and update scores.json."""
    run = run.expanduser().resolve()
    try:
        scores_file = run / 'scores.json'
        scores = common.strict_json(scores_file.read_text()) if scores_file.exists() else {}
        if case_id is None:
            case_id = scores.get('case_id')
            if not case_id:
                raise common.SetupError('Specify --case when case_id is not recorded in scores.json')
        configuration.load_environment()
        config = configuration.load_config()
        cases_file, _ = configuration.resolve_route(config)
        description = contracts.load_case_description(case_id, cases_file=cases_file)
        submission = {
            'data_table': common.strict_json((run / 'data_table.json').read_text()),
            'chart_code': (run / 'chart_code.py').read_text(encoding='utf-8'),
            'sources': common.strict_json((run / 'sources.json').read_text()),
        }
        contracts.validate_submission(submission)
        rendering.check_docker(config['docker_image'])
        with tempfile.TemporaryDirectory(prefix='widevis-reval-') as temp:
            spec = rendering.render(submission['chart_code'], submission['data_table'], Path(temp), image=config['docker_image'], spec_only=True)
        scores.update(L2={'status': 'incomplete', 'score': None}, overall=None, status='evaluation_incomplete')
        common.save_json(scores_file, scores)
        print('Re-evaluating L2 from saved submission:', run, flush=True)
        result = scoring.score_l2(description, submission['data_table'], spec, code=submission['chart_code'], config=config)
        scores['L2'] = result
        if all(isinstance(scores.get(k), dict) and scores[k].get('score') is not None for k in ('L1', 'L2', 'L3')):
            scores.update(status='complete', overall=sum(scores[k]['score'] for k in ('L1', 'L2', 'L3')) / 3)
        common.save_json(scores_file, scores)
        print(json.dumps({'status': result['status'], 'L2': result['score'], 'results': str(run)}, ensure_ascii=False))
        return 0 if result['score'] is not None else 2
    except (common.SetupError, common.APIError, OSError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
