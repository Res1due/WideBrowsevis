"""Compatibility exports for existing case verification scripts.

New framework code imports evaluation.execution.rendering directly.
"""
from .execution.rendering import render, worker
from .execution.sandbox import check_docker, docker_command
from .contracts import validate_submission, no_external_data
