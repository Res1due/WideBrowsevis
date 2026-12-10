"""One-case generation/evaluation pipeline and whole-run retry supervision."""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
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
    case_file = args.case.expanduser().resolve()
    attempt = 1
    while True:
        scores, metadata = run_once(args, run, case_file, attempt=attempt)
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


def run_once(args, run, case_file, *, attempt):
    """One complete attempt; retries are supervised outside the scoring pipeline."""
    case = case_file.parent
    metadata = {'case_file': str(case_file), 'started_at': datetime.now(timezone.utc).isoformat(),
                'submission_mode': 'file' if args.submission else {'search': 'native_search', 'no_browse': 'no_browse', 'agent': 'tool_calling_agent'}[args.mode],
                'generation_mode': None if args.submission else args.mode,
                'implementation': 'BV reconstruction with evidence-backed L2', 'reference_mode': 'frozen',
                'overall_formula': '(L1 + L2 + L3) / 3; all in percent'}
    scores = {'status': 'running', 'completion': None, 'L1': None, 'L2': None, 'L3': None, 'overall': None}
    phase = 'setup'
    try:
        description = contracts.load_case_description(case_file)
        metadata['case_id'] = description['id']
        data_rules = load_data_rules(case_file, description)
        scoring.l1_rules(data_rules)
        accepted_sources = common.strict_json((case / 'gold/accepted_sources.json').read_text())
        scoring.accepted_source_urls(accepted_sources)
        for relative in ['gold/gold_table.json', 'gold/chart.py']:
            if not (case / relative).is_file():
                raise common.SetupError('Missing case reference file: ' + str(case / relative))
        configuration.load_environment()
        config = configuration.load_config()
        agent_limits = None
        if args.mode == 'agent' and not args.submission:
            agent_limits = configuration.resolve_limits(config, max_steps=args.agent_max_steps, timeout=args.agent_timeout)
            metadata['retry'] = {'attempt': attempt, 'retries_used': attempt - 1,
                                 'max_retries': agent_limits['run_max_retries'],
                                 'max_attempts': 1 + agent_limits['run_max_retries'],
                                 'overwrite_previous_attempt': True,
                                 'usage_scope': 'last_attempt_only'}
        models = configuration.resolve_models(args.provider, args.model, args.mode, config=config)
        provider = models['generation_provider']
        metadata['models'] = models
        metadata['config'] = config
        generation_keys = [] if args.submission else [
            configuration.resolve_model_config(config, provider, models['generation_model'])['api_key_env']]
        judge_key = configuration.resolve_model_config(config, 'openai', config['judge_model'])['api_key_env']
        for key in set([judge_key] + generation_keys):
            if not os.getenv(key):
                raise common.SetupError(key + ' is unset in this process. Export it here or use the project .env.')
        metadata['docker_image_id'] = rendering.check_docker(config['docker_image'])
        if args.mode == 'agent' and not args.submission:
            metadata['agent'] = agent.preflight(config, provider=provider, model=models['generation_model'], max_steps=agent_limits['max_steps'], timeout=agent_limits['timeout_seconds'])
        common.save_json(run / 'run.json', metadata)
        phase = 'submission'
        if args.submission:
            (run / 'submission_input.txt').write_text(common.redact(args.submission.read_text(encoding='utf-8')), encoding='utf-8')
            try:
                submission = common.strict_json((run / 'submission_input.txt').read_text())
            except ValueError as exc:
                raise common.SubmissionError('Submission is not valid strict JSON') from exc
        elif args.mode == 'agent':
            submission = agent.generate_submission(description, provider=provider, model=models['generation_model'],
                output=run, config=config,
                max_steps=agent_limits['max_steps'], timeout=agent_limits['timeout_seconds'])
        else:
            submission = generation.generate_submission(description, provider=provider, model=models['generation_model'],
                                                        output=run, config=config, mode=args.mode)
        contracts.validate_submission(submission)
        common.save_json(run / 'submission.json', submission)
        (run / 'viz_code.py').write_text(common.redact(submission['viz_code']), encoding='utf-8')
        common.save_json(run / 'data_table.json', submission['data_table'])
        print('Rendering submitted code inside offline Docker...', flush=True)
        generated = rendering.render(submission['viz_code'], submission['data_table'], run / 'generated', image=config['docker_image'])
        scores['completion'] = True
        phase = 'reference'
        # Reference values/code stay in the evaluator, never in generation requests.
        gold = common.strict_json((case / 'gold/gold_table.json').read_text())
        reference = rendering.render((case / 'gold/chart.py').read_text(), gold, run / 'reference', image=config['docker_image'])
        phase = 'scoring'
        scores['L1'] = scoring.score_l1(submission, gold, data_rules, accepted_sources)
        print('Scoring L2 from offline runtime evidence (one GPT judgment)...', flush=True)
        scores['L2'] = scoring.score_l2(description, submission['data_table'], generated, code=submission['viz_code'], config=config, output=run)
        common.save_json(run / 'revision_review.json', scores['L1']['differences'])
        common.save_json(run / 'scores.json', scores)
        phase = 'judge'
        print('Comparing reference image and generated image with GPT...', flush=True)
        scores['L3'] = scoring.judge(config['judge_model'], run / 'reference/chart.png', run / 'generated/chart.png', run, query=description['query'], config=config)
        if all(scores[k]['score'] is not None for k in ['L1','L2','L3']):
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
        # Only after Agent shutdown; diagnostics never become observations or official scores.
        if args.mode == 'agent' and scores['status'] in {'completion_failed', 'evaluation_incomplete'}:
            try:
                work = (run / 'agent/work').resolve()
                table_file = work / 'data_table.json'
                if table_file.is_file() and not table_file.is_symlink() and table_file.resolve().is_relative_to(work):
                    rows = common.strict_json(table_file.read_text())
                    log_file = work / 'extraction_log.json'
                    log = common.strict_json(log_file.read_text()) if log_file.is_file() and not log_file.is_symlink() else {'source_urls': []}
                    diagnostic = scoring.score_l1({'data_table': rows, 'extraction_log': log},
                        common.strict_json((case / 'gold/gold_table.json').read_text()), data_rules, accepted_sources)
                    folder = run / 'diagnostics'
                    folder.mkdir(exist_ok=True)
                    common.save_json(folder / 'l1_data_only.json', {'note': 'Data-only diagnostic after Agent termination; not the official score or feedback to the model', 'L1': diagnostic})
            except (OSError, ValueError, TypeError, KeyError, AttributeError, common.SetupError):
                pass  # A malformed partial table must not mask the actual failure.
        if scores['status'] == 'evaluation_incomplete' and phase != 'submission':
            metadata['retryable'] = False
        metadata['finished_at'] = datetime.now(timezone.utc).isoformat()
        metadata['phase'] = phase
        common.save_json(run / 'run.json', metadata)
        common.save_json(run / 'scores.json', scores)
    return scores, metadata


def load_data_rules(case_file, description):
    policy = common.strict_json((case_file.parent / 'gold/policy.json').read_text())
    # L1 author metadata stays independent of visualization evaluation.
    return {**policy, 'columns':list(description['attributes'])}


def reevaluate_l2(run, case_file=None):
    """Overwrite only derived L2 evidence and update the combined score if present."""
    run = run.expanduser().resolve()
    try:
        metadata = common.strict_json((run / 'run.json').read_text())
        case_file = case_file or Path(metadata['case_file'])
        description = contracts.load_case_description(case_file.expanduser().resolve())
        if metadata.get('case_id') and metadata['case_id'] != description['id']:
            raise common.SetupError('Case ID does not match the saved run')
        submission = common.strict_json((run / 'submission.json').read_text())
        contracts.validate_submission(submission)
        spec = common.strict_json((run / 'generated/chart.vl.json').read_text())
        configuration.load_environment()
        config = configuration.load_config()
        rendering.check_docker(config['docker_image'])
        scores_file = run / 'scores.json'
        scores = common.strict_json(scores_file.read_text()) if scores_file.exists() else {}
        # Persist incomplete state first, so a killed process cannot leave a stale score.
        scores.update(L2={'status':'incomplete','score':None}, overall=None, status='evaluation_incomplete')
        common.save_json(scores_file,scores)
        print('Re-evaluating L2 from saved submission:', run, flush=True)
        result = scoring.score_l2(description,submission['data_table'],spec,code=submission['viz_code'],config=config,output=run)
        scores['L2'] = result
        if all(isinstance(scores.get(k),dict) and scores[k].get('score') is not None for k in ('L1','L2','L3')):
            scores.update(status='complete',overall=sum(scores[k]['score'] for k in ('L1','L2','L3'))/3)
        common.save_json(scores_file,scores)
        print(json.dumps({'status':result['status'],'L2':result['score'],'results':str(run)},ensure_ascii=False))
        return 0 if result['score'] is not None else 2
    except (common.SetupError,common.APIError,OSError,ValueError,KeyError) as exc:
        print(str(exc),file=sys.stderr)
        return 2
