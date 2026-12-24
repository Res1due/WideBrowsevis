"""Run-scoped files, bounded observations and final artifact validation."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import time
import uuid
from .. import common, config as configuration, contracts
from ..common import BudgetExceeded, InfrastructureFailure
from ..execution import rendering, sandbox
from . import web


class SubmissionResult(dict):
    """Keep the complete payload while showing only diagnostics in tool history."""
    def __init__(self, submission, report):
        super().__init__(submission)
        self.report = report

    def __str__(self):
        return json.dumps(self.report, ensure_ascii=False)


class AgentWorkspace:
    def __init__(self, output, config, *, deadline, token):
        self.root = Path(output).resolve() / 'agent'
        self.resources = self.root / 'resources'
        self.work = self.root / 'work'
        self.config = config
        self.limits = configuration.resolve_limits(config)
        self.deadline = deadline
        self.token = token
        self.manifest = []
        self.sequence = 0
        self.accepted = None
        self.public_attributes = ()
        self.submission_count = 0
        self.previous_submission_rows = None
        self.last_submission_check = None
        self.tmp = self.root / 'tmp'
        for folder in [self.resources, self.work, self.tmp]:
            folder.mkdir(parents=True, exist_ok=True)
        self.work.chmod(0o777)

    def remaining(self, cap=None):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise BudgetExceeded('Agent wall-clock budget exhausted')
        return min(self.limits['tool_timeout_seconds'] if cap is None else cap, remaining)

    def event(self, kind, **fields):
        self.sequence += 1
        row = {'sequence': self.sequence, 'at': datetime.now(timezone.utc).isoformat(), 'kind': kind, **fields}
        with (self.root / 'events.jsonl').open('a') as f:
            f.write(common.redact(json.dumps(row, ensure_ascii=False, default=str)) + '\n')

    def work_path(self, path):
        if not isinstance(path, str) or not path.strip() or Path(path).is_absolute():
            raise ValueError('Use a relative submission file path inside work/, e.g. work/data_table.json')
        candidate = self.root / path
        resolved = candidate.resolve()
        if candidate.is_symlink() or not resolved.is_relative_to(self.work.resolve()) or not resolved.is_file():
            raise ValueError('Submission files must be regular files inside work/')
        if resolved.stat().st_size > 64 * 1024 * 1024:
            raise ValueError('File exceeds 64 MB')
        return resolved

    def search(self, query):
        return web.search(self, query)

    def fetch(self, urls):
        return web.fetch(self, urls)

    def docker_job(self, request, code=None):
        with tempfile.TemporaryDirectory(prefix='widevis-agent-', dir=self.tmp) as tmp:
            tmp = Path(tmp)
            inputs, outputs = tmp / 'input', tmp / 'output'
            inputs.mkdir(mode=0o755)
            outputs.mkdir(mode=0o777)
            outputs.chmod(0o777)
            (inputs / 'request.json').write_text(json.dumps(request))
            if code is not None:
                (inputs / 'code.py').write_text(code)
            log_path = self.root / f'worker_{uuid.uuid4().hex[:10]}.log'
            outcome = sandbox.run_container(self.config['agent']['worker_image'], [
                (inputs, '/input', True), (outputs, '/output', False),
                (self.resources, '/resources', True), (self.work, '/work', False)],
                log_path, timeout=self.remaining(), token=self.token, entrypoint='python',
                command=['-m', 'evaluation.execution.worker'], tmpfs_mb=128)
            path = outputs / 'result.json'
            if outcome.timed_out:
                result = {'ok': False, 'error': f"Python/reader tool timed out (up to {self.limits['tool_timeout_seconds']} seconds or remaining run budget)"}
            elif outcome.returncode == 125:
                raise InfrastructureFailure('Docker could not launch agent worker')
            elif path.is_file() and not path.is_symlink() and path.stat().st_size < 2 * 1024 * 1024:
                result = common.strict_json(path.read_text())
            else:
                result = {'ok': False, 'error': 'Worker exited without result', 'exit_code': outcome.returncode}
            with log_path.open('rb') as log:
                result['stdout'] = common.redact(log.read(8000).decode(errors='replace'))
            result['stdout_bytes_total'] = log_path.stat().st_size
            result['stdout_truncated'] = result['stdout_bytes_total'] > 8000
            if result['stdout_truncated']:
                result['stdout_notice'] = 'Only the first 8000 log bytes are shown. Save the complete table in /work and submit its file path; do not reduce the task scope to fit this excerpt.'
            result['log_file'] = log_path.name
        return result

    def read_resource(self, resource_id, selector='', offset=0, limit=8000):
        record = next((r for r in self.manifest if r['resource_id'] == resource_id), None)
        if not record or offset < 0 or not 1 <= limit <= 16000:
            return {'ok': False, 'error': 'Unknown resource, negative offset or limit outside 1..16000'}
        request = {'operation': 'read', 'file': record['file'], 'kind': record['kind'],
                   'selector': selector, 'offset': offset, 'limit': limit}
        result = self.docker_job(request)
        self.event('read_resource', resource_id=resource_id, selector=selector, offset=offset, result=result)
        return result

    def run_python(self, code):
        result = self.docker_job({'operation': 'python'}, code=code)
        result['workspace'] = self.summary()
        self.event('run_python', code=code, result=result)
        return result

    def summary(self):
        files = [str(p.relative_to(self.root)) for p in self.work.rglob('*') if p.is_file() and not p.is_symlink()][:40]
        progress = ''
        path = self.work / 'progress.json'
        if path.is_file() and not path.is_symlink():
            with path.open('rb') as f:
                progress = f.read(4000).decode(errors='replace')
        return {'downloaded_resources': len(self.manifest), 'files': files,
                'self_reported_progress_excerpt': progress, 'last_submission_check': self.last_submission_check}

    def delivery_check(self):
        """Inspect only the agent's public workspace, without changing submission state."""
        result = {}
        for name in ('data_table.json', 'chart_code.py', 'sources.json'):
            try:
                path = self.work_path('work/' + name)
                value = common.strict_json(path.read_text()) if name.endswith('.json') else path.read_text()
                if name == 'data_table.json':
                    if not isinstance(value, list) or not value or not all(isinstance(row, dict) for row in value):
                        raise ValueError('Expected a nonempty array of row objects')
                    missing = sorted({field for row in value for field in self.public_attributes if field not in row})
                    result[name] = {'rows': len(value), 'missing_fields': missing}
                elif name == 'sources.json':
                    if not isinstance(value, list) or not all(isinstance(url, str) for url in value):
                        raise ValueError('Expected an array of source URL strings')
                    result[name] = {'urls': len(value)}
                else:
                    compile(value, name, 'exec')
                    result[name] = 'Python syntax valid'
            except (ValueError, OSError, SyntaxError) as exc:
                result[name] = str(exc)
        return result

    def prepare_submission(self, answer):
        """Resolve transport-only file references into the unchanged submission contract."""
        if not isinstance(answer, dict):
            raise common.SubmissionError('final_answer.answer must be an object')
        values = dict(answer)
        reason = values.pop('row_reduction_reason', '')
        if not isinstance(reason, str):
            raise common.SubmissionError('row_reduction_reason must be a string')
        paths, hashes = {}, {}
        if set(values) == {'table_path', 'code_path', 'sources_path'}:
            contents = {}
            for key, path in values.items():
                source = self.work_path(path)
                raw = source.read_bytes()
                contents[key] = raw.decode('utf-8')
                paths[key] = str(source.relative_to(self.root))
                hashes[key] = hashlib.sha256(raw).hexdigest()
            submission = {'data_table': common.strict_json(contents['table_path']),
                          'chart_code': contents['code_path'],
                          'sources': common.strict_json(contents['sources_path'])}
            mode = 'files'
        else:
            submission, mode = values, 'inline'
        contracts.validate_submission(submission)
        # Freeze the resolved contents once, before rendering or further model calls.
        submission = common.strict_json(json.dumps(submission, ensure_ascii=False, allow_nan=False))
        rows = submission['data_table']
        fields = list(self.public_attributes) or list(rows[0])[:40]
        missing = {key: sum(key not in row for row in rows) for key in self.public_attributes}
        missing = {key: count for key, count in missing.items() if count}
        digest = hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True,
                                           separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        self.submission_count += 1
        snapshots = self.root / 'submissions'
        snapshots.mkdir(exist_ok=True)
        snapshot = snapshots / f'{self.submission_count:04d}.json'
        common.save_json(snapshot, submission)
        decreased = self.previous_submission_rows is not None and len(rows) < self.previous_submission_rows
        report = {'attempt': self.submission_count, 'mode': mode, 'rows': len(rows),
                  'table_sha256': digest, 'paths': paths, 'file_sha256': hashes,
                  'snapshot': str(snapshot.relative_to(self.root)),
                  'checked_fields': fields, 'missing_attributes': missing,
                  'null_counts': {key: sum(key in row and row[key] is None for row in rows) for key in fields},
                  'previous_rows': self.previous_submission_rows, 'row_count_decreased': decreased,
                  'row_reduction_reason': reason.strip(),
                  'coverage': 'Not verified against query scope or hidden reference data.'}
        self.last_submission_check = report
        self.event('submission_check', **report)
        if missing:
            raise common.SubmissionError('Missing declared attributes in table rows: ' + json.dumps(missing))
        if decreased and not reason.strip():
            raise common.SubmissionError(
                f'Table rows decreased from {self.previous_submission_rows} to {len(rows)}. '
                'Restore the full table when repairing chart code. If the reduction corrects the data scope, '
                'explain it in answer.row_reduction_reason and resubmit; this is not a correctness approval.')
        self.previous_submission_rows = len(rows)
        return SubmissionResult(submission, report)

    def render_chart(self, table_path, code_path):
        try:
            table = common.strict_json(self.work_path(table_path).read_text())
            code = self.work_path(code_path).read_text()
            contracts.validate_submission({'data_table': table, 'chart_code': code, 'sources': []})
            destination = self.root / 'trials' / uuid.uuid4().hex[:10]
            rendering.render(code, table, destination, self.config['docker_image'], timeout=self.remaining(),
                             agent_token=self.token, temp_parent=self.tmp)
            result = {'ok': True, 'preview': str((destination / 'chart.png').relative_to(self.root))}
        except common.SetupError as exc:
            raise InfrastructureFailure(str(exc)) from exc
        except (common.SubmissionError, ValueError, OSError) as exc:
            result = {'ok': False, 'error_type': type(exc).__name__, 'error': str(exc)}
        self.event('render_chart', result=result)
        return result

    def validate_final(self, answer, memory, agent=None):
        # Validate the shared submission contract and freeze a JSON copy so
        # subsequent changes cannot affect the object passed to the evaluator.
        contracts.validate_submission(answer)
        submission = common.strict_json(json.dumps(answer, ensure_ascii=False, allow_nan=False))
        destination = self.root / 'trials' / ('final-' + uuid.uuid4().hex[:10])
        try:
            rendering.render(submission['chart_code'], submission['data_table'], destination,
                             self.config['docker_image'], timeout=self.remaining(), agent_token=self.token, temp_parent=self.tmp)
        except common.SetupError as exc:
            raise InfrastructureFailure(str(exc)) from exc
        self.accepted = submission
        self.event('final_validated', rows=len(submission['data_table']),
                   submission_check=self.last_submission_check)
        return True

