"""Optional CLI wrapper for recording session launch attribution."""

import json
import os
import pathlib
import subprocess
import sys
import time

from webtree.config import Config
from webtree.repositories import resolve_repo_root


def main():
    args = sys.argv[1:]
    if not args or pathlib.Path(args[0]).name not in ('claude', 'codex', 'agy', 'antigravity'):
        raise SystemExit('Usage: wt {claude|codex|agy} [arguments...]')
    cwd = str(pathlib.Path.cwd())
    try:
        branch = subprocess.run(['git', 'branch', '--show-current'], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        branch = ''
    registry = Config.from_env().registry_path
    registry.parent.mkdir(parents=True, exist_ok=True)
    record = dict(ts=int(time.time()*1000), cli=pathlib.Path(args[0]).name, repoRoot=resolve_repo_root(cwd), branch=branch, cwd=cwd)
    with registry.open('a') as stream:
        stream.write(json.dumps(record) + '\n')
    os.execvp(args[0], args)
