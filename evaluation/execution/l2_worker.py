"""Offline Vega observation; no task-specific computation or generated evaluator code."""
from __future__ import annotations
import json
from pathlib import Path
import subprocess
import tempfile
from .. import common, contracts
from . import sandbox


def worker():
    import vl_convert as vlc
    request = common.strict_json(Path('/input/request.json').read_text())
    spec = request.pop('spec')
    contracts.no_external_data(spec)
    compiled = vlc.vegalite_to_vega(spec)
    if isinstance(compiled, str):
        compiled = common.strict_json(compiled)
    request['vega'] = compiled
    result = subprocess.run(['node', '/app/evaluation/execution/chart_probe.js'],
                            input=json.dumps(request, allow_nan=False), text=True, capture_output=True,
                            timeout=common.RENDER_TIMEOUT - 5)
    if result.returncode:
        raise RuntimeError(result.stderr[-3000:])
    common.save_json(Path('/output/observed.json'), common.strict_json(result.stdout))


def probe(spec, image, max_states=6):
    """Only the submitted spec enters this container, never reference data or keys."""
    with tempfile.TemporaryDirectory(prefix='widevis-l2-') as tmp:
        base = Path(tmp); inputs = base / 'input'; outputs = base / 'output'
        inputs.mkdir(); outputs.mkdir(mode=0o777); outputs.chmod(0o777)
        common.save_json(inputs / 'request.json', {'spec': spec, 'max_states': max_states})
        log = base / 'log.txt'
        result = sandbox.run_container(image, [(inputs, '/input', True), (outputs, '/output', False)],
            log, timeout=common.RENDER_TIMEOUT, entrypoint='python', command=['-m', 'evaluation.execution.l2_worker'])
        if result.timed_out or result.returncode:
            raise common.SetupError('L2 runtime failed: ' + log.read_text(errors='replace')[-3000:])
        path = outputs / 'observed.json'
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024 * 1024:
            raise common.SetupError('Unsafe or missing L2 observation')
        return common.strict_json(path.read_text())


if __name__ == '__main__':
    worker()
