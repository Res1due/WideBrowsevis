"""Render submitted/reference tables through the shared offline sandbox."""
from __future__ import annotations
import json
from pathlib import Path
import shutil
import tempfile
from .. import common
from ..contracts import no_external_data
from .sandbox import docker_command, check_docker
from . import sandbox


def capture_dataframes(scope, pd, source_columns, source_rows):
    """End-of-execution samples, not a claim to observe every intermediate step."""
    frames, seen = [], set()
    for name, value in scope.items():
        if not isinstance(value,pd.DataFrame) or id(value) in seen: continue
        seen.add(id(value))
        columns = [str(c) for c in value.columns]
        derived = [c for c in columns if c not in source_columns]
        frames.append((name,value,columns,derived))
    frames.sort(key=lambda x:(not bool(x[3]),len(x[1])!=source_rows,-sum(c in source_columns for c in x[2])))
    result = {'status':'observed','candidate_frames':len(frames),'frames':[],
              'scope':'DataFrames still bound to variables at code completion; no overwritten/temporary objects'}
    for name,frame,columns,derived in frames[:3]:
        indices = list(dict.fromkeys([0,len(frame)//2,len(frame)-1])) if len(frame) else []
        sample = frame.iloc[indices].copy();sample.columns = columns
        result['frames'].append({'variable':name,'row_count':len(frame),'column_count':len(columns),
            'source_columns':[c for c in columns if c in source_columns],'derived_columns':derived,
            'samples':common.strict_json(sample.to_json(orient='records',date_format='iso',double_precision=15)),
            'sampled_rows':len(indices),'truncated':len(indices)<len(frame)})
    result['displayed_frames']=len(result['frames'])
    result['frames_truncated']=len(result['frames'])<len(frames)
    return result


def worker():
    # This branch is ONLY invoked inside the Docker image, without host secrets.
    import pandas as pd
    import altair as alt
    import vl_convert as vlc
    alt.data_transformers.disable_max_rows()
    table = common.strict_json(Path('/input/table.json').read_text())
    code = Path('/input/code.py').read_text()
    source_columns = list(dict.fromkeys(k for row in table for k in row))
    scope = {'df': pd.DataFrame(table), '__name__': 'evaluation', '__file__': '/input/code.py'}
    exec(compile(code, '/input/code.py', 'exec'), scope)
    chart = scope.get('chart')
    if not isinstance(chart, alt.TopLevelMixin):
        raise common.SubmissionError('chart_code must assign an Altair chart to chart')
    spec = chart.to_dict(validate=True)
    no_external_data(spec)
    out = Path('/output')
    common.save_json(out / 'chart.vl.json', spec)
    if Path('/input/capture_calculation').exists():
        try:
            calculation = capture_dataframes(scope,pd,source_columns,len(table))
        except Exception as exc:
            calculation = {'status':'inconclusive','error':str(exc)[:1000],'frames':[]}
        common.save_json(out / 'calculation.json',calculation)
    if Path('/input/spec_only').exists():
        return
    (out / 'chart.html').write_text(vlc.vegalite_to_html(spec, bundle=True), encoding='utf-8')
    (out / 'chart.png').write_bytes(vlc.vegalite_to_png(spec, scale=1))


def render(code, table, destination, image, timeout=common.RENDER_TIMEOUT, *, agent_token=None, temp_parent=None, spec_only=False, capture_calculation=False):
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='bv-render-', dir=temp_parent) as temp:
        base = Path(temp)
        inputs, outputs = base / 'input', base / 'output'
        inputs.mkdir(mode=0o755)
        outputs.mkdir(mode=0o777)
        outputs.chmod(0o777)
        (inputs / 'code.py').write_text(code, encoding='utf-8')
        (inputs / 'table.json').write_text(json.dumps(table, ensure_ascii=False, allow_nan=False), encoding='utf-8')
        if spec_only:
            (inputs / 'spec_only').touch()
        if capture_calculation:
            (inputs / 'capture_calculation').touch()
        log_path = base / 'log.txt'
        result = sandbox.run_container(image, [(inputs, '/input', True), (outputs, '/output', False)],
                                       log_path, timeout=timeout, token=agent_token)
        with log_path.open('rb') as log:
            text = common.redact(log.read(65536).decode('utf-8', errors='replace'))
        (destination / 'render.log').write_text(text, encoding='utf-8')
        if result.timed_out:
            raise common.SubmissionError(f'Container exceeded {timeout} seconds')
        if result.returncode:
            if result.returncode == 125:
                raise common.SetupError('Docker failed to start a container: ' + text[-2000:])
            raise common.SubmissionError('Chart execution/render failed: ' + text[-3000:])
        filenames = ['chart.vl.json'] if spec_only else ['chart.vl.json','chart.html','chart.png']
        if capture_calculation: filenames.append('calculation.json')
        for filename in filenames:
            source = outputs / filename
            if source.is_symlink() or not source.is_file() or not 0 < source.stat().st_size <= 64 * 1024 * 1024:
                raise common.SubmissionError('Missing, unsafe or oversized render artifact: ' + filename)
            shutil.copyfile(source, destination / filename)
    spec = common.strict_json((destination / 'chart.vl.json').read_text())
    no_external_data(spec)
    if not spec_only and not (destination / 'chart.png').read_bytes().startswith(b'\x89PNG\r\n\x1a\n'):
        raise common.SubmissionError('Invalid rendered PNG')
    return spec
