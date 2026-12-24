"""Shared paths, error types, JSON/log helpers."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import unicodedata


ROOT = Path(__file__).resolve().parents[1]
CASE_ID = 'case_002'
CASES_FILE = ROOT / 'datasets' / 'cases_zh.json'
CASE = ROOT / 'reference' / 'zh' / CASE_ID
API_TIMEOUT = 900
RENDER_TIMEOUT = 120
JUDGE_MODEL = 'gpt-6.2-sol'
SECRET_ENV_NAMES = set()
L3_MAX = {'analytical_expression': 20, 'multi_object_comparison': 20,
          'semantic_clarity': 20, 'visual_clarity': 20, 'design_consistency': 20}


class SetupError(Exception):
    """Local infrastructure failure, never a scored model failure."""


class SubmissionError(Exception):
    """Invalid or non-renderable model submission."""


class APIError(Exception):
    """Provider/network failure, never a scored model failure."""


class BillingError(APIError):
    """Credits or account quota exhausted; neither request nor run may retry."""


def is_billing_error(error):
    """Inspect wrapped SDK errors as well as HTTP bodies; a plain 429 is not billing."""
    pending, seen, parts = [error], set(), []
    while pending:
        item = pending.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, BillingError):
            return True
        if isinstance(item, BaseException):
            parts.append(str(item))
            pending.extend(getattr(item, key, None) for key in
                           ['body', 'code', 'type', '__cause__', '__context__'])
        elif isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
        elif isinstance(item, str):
            parts.append(item)
    text = ' '.join(parts).casefold().replace('_', ' ').replace('-', ' ')
    return any(marker in text for marker in [
        'credit balance exhausted', 'insufficient quota', 'insufficient balance',
        'billing hard limit reached', 'organization spend limit exceeded',
        'project spend limit exceeded', 'organization usage limit exceeded',
        'no credits remaining', 'not enough credits', 'out of credits',
        'prepayment credits are depleted',
        'exceeded your current quota', 'monthly credit limit',
        '余额不足', '余额已耗尽', '余额已用尽', '账户欠费',
    ])


def redact(text):
    for name, value in os.environ.items():
        if value and (name in SECRET_ENV_NAMES or re.search(r'(API_KEY|TOKEN|SECRET)', name, re.I)):
            text = text.replace(value, '[REDACTED]')
    return text


def save_json(path, value):
    path.write_text(redact(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)) + '\n', encoding='utf-8')


def strict_json(text):
    def invalid(value):
        raise ValueError('Non-finite JSON number: ' + value)

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate JSON key: ' + key)
            result[key] = value
        return result

    return json.loads(text, parse_constant=invalid, object_pairs_hook=unique)


def normalize_name(value):
    return re.sub(r'\s+', '_', unicodedata.normalize('NFKC', str(value)).strip().casefold())


class BudgetExceeded(BaseException):
    """Must escape smolagents' model/tool repair loop."""


class InfrastructureFailure(BaseException):
    """A broken service/container is not a model completion failure."""


class ServiceFailure(BaseException):
    """Infrastructure failures must escape the model's repair loop."""
