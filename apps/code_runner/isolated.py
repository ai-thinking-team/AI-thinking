"""The optional isolated runner (see runner_service): a separate service that runs programs in containers.

Without one, programs run in the learner's own browser. They never run inside this process.
"""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from django.conf import settings

from .results import read_result

MAX_RESPONSE_BYTES = 8_000_000

_local_process = None


class RunnerUnavailable(RuntimeError):
    pass


def isolated_runner_configured():
    return bool(settings.CODE_RUNNER_URL)


def run_isolated(*, language, source, inputs, seconds):
    ensure_local_runner_started(settings.CODE_RUNNER_URL)
    request = Request(
        f'{settings.CODE_RUNNER_URL.rstrip("/")}/execute',
        data=json.dumps({
            'language': language, 'source': source, 'inputs': inputs, 'seconds': seconds,
        }).encode('utf-8'),
        headers={'Content-Type': 'application/json', 'X-Runner-Token': settings.CODE_RUNNER_AUTH_TOKEN},
        method='POST',
    )
    try:
        with urlopen(request, timeout=settings.CODE_RUNNER_TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError('The answer is too long.')
        return read_result(json.loads(raw), len(inputs))
    # Unreachable, refused, or not a result.
    except (OSError, ValueError) as error:
        raise RunnerUnavailable(str(error)) from error


def _port_open(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=0.15):
            return True
    except OSError:
        return False


def ensure_local_runner_started(url):
    """Start the runner of a developer's own computer on demand; never in production."""
    global _local_process
    address = urlparse(url)
    if (
        settings.IS_PRODUCTION or not settings.CODE_RUNNER_AUTOSTART
        or address.hostname not in {'127.0.0.1', 'localhost', '::1'}
    ):
        return
    port = address.port or 8765
    if _port_open(port) or (_local_process and _local_process.poll() is None):
        return

    root = Path(__file__).resolve().parents[2]
    options = {}
    if os.name == 'nt':
        command = [
            'powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
            '-File', str(root / 'runner_service' / 'start.ps1'),
        ]
        hidden = subprocess.STARTUPINFO()
        hidden.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        hidden.wShowWindow = subprocess.SW_HIDE
        options = {'startupinfo': hidden, 'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        command = [sys.executable, '-m', 'runner_service.server']
    try:
        _local_process = subprocess.Popen(
            command, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            **options,
        )
    except OSError:
        return
    deadline = time.monotonic() + settings.CODE_RUNNER_AUTOSTART_TIMEOUT_SECONDS
    while time.monotonic() < deadline and _local_process.poll() is None and not _port_open(port):
        time.sleep(0.1)
