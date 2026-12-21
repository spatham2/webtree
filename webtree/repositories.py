"""Canonical working directory attribution shared by all providers."""

from functools import lru_cache
from pathlib import Path
import subprocess
from urllib.parse import unquote, urlparse


@lru_cache(maxsize=4096)
def resolve_repo_root(raw_path: str) -> str:
    if not raw_path:
        return ""
    if raw_path.startswith("file://"):
        raw_path = unquote(urlparse(raw_path).path)
    path = Path(raw_path).expanduser().resolve()
    try:
        result = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel", "--git-common-dir"],
            capture_output=True, text=True, timeout=3, check=True,
        ).stdout.splitlines()
        root = Path(result[0]).resolve()
        common = Path(result[1])
        if not common.is_absolute():
            common = path / common
        common = common.resolve()
        if common.name == ".git":
            return str(common.parent)
        return str(root)
    except (OSError, subprocess.SubprocessError, IndexError):
        return str(path)
