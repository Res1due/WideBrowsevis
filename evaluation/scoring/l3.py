"""Score the rendered chart on five visual dimensions."""
from __future__ import annotations
import base64
import math
from .. import common, config as configuration
from ..generation import native_api as providers


def validate_judgment(value):
    if not isinstance(value, dict) or set(value) != set(common.L3_MAX) | {'overall'}:
        raise common.APIError('Judge JSON must contain the configured criteria and overall')
    total = 0
    for key, limit in {**common.L3_MAX, 'overall': 100}.items():
        row = value[key]
        if not isinstance(row, dict) or set(row) != {'score', 'max', 'comment'}:
            raise common.APIError('Invalid judge criterion: ' + key)
        score = row['score']
        if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= limit or row['max'] != limit or not isinstance(row['comment'], str):
            raise common.APIError('Judge score or maximum out of range: ' + key)
        if key != 'overall':
            total += score
    reported = value['overall']['score']
    value['overall']['score'] = total
    return {'score': total, 'criteria': value, 'judge_reported_overall': reported,
            'image_order': ['reference', 'submission'], 'state': 'default interaction state only'}


def judge(model, reference, generated, output, *, query, config=None):
    prompt = configuration.load_prompts()['l3_prompt'] + '\nTASK QUERY (primary requirements):\n' + query
    content = [{'type': 'input_text', 'text': prompt}]
    for path in [reference, generated]:
        content.append({'type': 'input_image', 'image_url': 'data:image/png;base64,' + base64.b64encode(path.read_bytes()).decode('ascii'), 'detail': 'high'})
    common.save_json(output / 'judge_request.json', {'model': model, 'prompt': prompt,
              'images': [{'role': role, 'file': str(p)} for role, p in [('reference', reference), ('submission', generated)]]})
    body = providers.api_post('openai', {'model': model, 'input': [{'role': 'user', 'content': content}],
                    'text': {'format': {'type': 'json_object'}}, 'max_output_tokens': 4096, 'store': False}, output, 'judge', config=config)
    try:
        return validate_judgment(common.strict_json(providers.response_text(body, common.APIError)))
    except ValueError as exc:
        raise common.APIError('Judge did not return valid JSON') from exc
