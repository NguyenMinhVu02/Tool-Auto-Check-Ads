"""Fake AI CLIs for tests. They must win on PATH on every platform: otherwise a test silently
runs the developer's real Claude/Codex CLI and spends their quota."""
import os
from pathlib import Path
import sys


def fake_cli(directory, name, body):
    """Fake CLI chạy được trên Windows (file .cmd gọi Python, như codex.cmd thật) lẫn POSIX."""
    directory = Path(directory)
    (directory / f'{name}.py').write_text(body, encoding='utf-8')
    if os.name == 'nt':
        (directory / f'{name}.cmd').write_text(f'@"{sys.executable}" "%~dp0{name}.py" %*\r\n', encoding='utf-8')
    else:
        launcher = directory / name
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/{name}.py" "$@"\n')
        launcher.chmod(0o755)


def on_path(directory):
    return {'PATH': f"{directory}{os.pathsep}{os.environ['PATH']}"}
