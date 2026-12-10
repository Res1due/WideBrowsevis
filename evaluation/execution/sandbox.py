"""One offline Docker boundary: limits, launch, timeout and cleanup."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess
import uuid
from .. import common


def docker_command():
    docker = shutil.which('docker')
    if not docker and Path('/usr/local/bin/docker').is_file():
        docker = '/usr/local/bin/docker'
    if not docker:
        raise common.SetupError('Install Docker Desktop first; host execution is not supported.')
    return docker


def check_docker(image):
    docker = docker_command()
    try:
        probe = subprocess.run([docker, 'info', '--format', '{{.ServerVersion}}'], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise common.SetupError('Docker is unavailable. Start Docker Desktop and retry.') from exc
    if probe.returncode:
        raise common.SetupError('Docker is not running. On macOS run: open -a Docker; wait until its engine is ready, then retry.')
    inspect = subprocess.run([docker, 'image', 'inspect', image], capture_output=True, timeout=15)
    if inspect.returncode:
        raise common.SetupError(f'Build the configured renderer first: docker build -f Dockerfile.bv -t {image} .')
    return common.strict_json(inspect.stdout.decode())[0]['Id']


def cleanup_containers(token):
    docker = docker_command()
    try:
        result = subprocess.run([docker, 'ps', '-aq', '--filter', 'label=widevis.agent_run=' + token], capture_output=True, text=True, timeout=10)
        ids = result.stdout.split()
        if ids:
            subprocess.run([docker, 'rm', '-f', *ids], capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        pass


@dataclass(frozen=True)
class ContainerResult:
    returncode: int | None
    timed_out: bool


def container_args(image, mounts, *, name, token=None, entrypoint=None, command=(), tmpfs_mb=256):
    args = [docker_command(), 'run', '--rm', '--name', name, '--pull=never',
            '--network=none', '--read-only', '--user=65534:65534', '--cap-drop=ALL',
            '--security-opt=no-new-privileges', '--cpus=2', '--memory=2g', '--memory-swap=2g',
            '--pids-limit=128', '--ulimit', 'fsize=67108864:67108864',
            '--tmpfs', f'/tmp:rw,noexec,nosuid,size={tmpfs_mb}m']
    if token:
        args += ['--label', 'widevis.agent_run=' + token]
    for source, target, readonly in mounts:
        args += ['--mount', f'type=bind,source={Path(source).resolve()},target={target}' + (',readonly' if readonly else '')]
    if entrypoint:
        args += ['--entrypoint', entrypoint]
    return args + [image, *command]


def run_container(image, mounts, log_path, *, timeout, token=None, entrypoint=None, command=(), tmpfs_mb=256):
    """Only trusted code supplies images/mounts; no credentials or host execution."""
    name = 'widevis-' + uuid.uuid4().hex
    args = container_args(image, mounts, name=name, token=token,
                          entrypoint=entrypoint, command=command, tmpfs_mb=tmpfs_mb)
    try:
        with Path(log_path).open('wb') as log:
            try:
                process = subprocess.run(args, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
                return ContainerResult(process.returncode, False)
            except subprocess.TimeoutExpired:
                return ContainerResult(None, True)
    finally:
        # --rm covers normal exit; explicit removal also covers a timed-out client.
        try:
            subprocess.run([docker_command(), 'rm', '-f', name], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass
