"""Score the rendered chart on five visual dimensions."""
from __future__ import annotations
import base64
import math
from pathlib import Path
import tempfile
from .. import common, config as configuration
from ..generation import native_api as providers


def validate_judgment(value):
    if not isinstance(value, dict) or set(value) != set(common.L3_MAX):
        raise common.APIError('Judge JSON must contain the configured criteria')
    total = 0
    for key, limit in common.L3_MAX.items():
        row = value[key]
        if not isinstance(row, dict) or set(row) != {'score', 'reason'}:
            raise common.APIError('Invalid judge criterion: ' + key)
        score = row['score']
        if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= limit or not isinstance(row['reason'], str) or not row['reason'].strip():
            raise common.APIError('Judge score or reason invalid: ' + key)
        total += score
    return {'score': total, 'criteria': value}


def judge(model, reference, generated, output=None, *, query, config=None):
    prompt = configuration.load_prompts()['l3_prompt'] + '\nTASK QUERY (primary requirements):\n' + query
    content = [{'type': 'input_text', 'text': prompt}]
    for path in [reference, generated]:
        content.append({'type': 'input_image', 'image_url': 'data:image/png;base64,' + base64.b64encode(path.read_bytes()).decode('ascii'), 'detail': 'high'})
    with tempfile.TemporaryDirectory(prefix='widevis-l3-api-') as scratch:
        body = providers.api_post('openai', {'model': model, 'input': [{'role': 'user', 'content': content}],
                        'text': {'format': {'type': 'json_object'}}, 'max_output_tokens': 4096, 'store': False}, Path(scratch), 'judge', config=config)
    try:
        return validate_judgment(common.strict_json(providers.response_text(body, common.APIError)))
    except ValueError as exc:
        raise common.APIError('Judge did not return valid JSON') from exc
