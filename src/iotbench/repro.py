"""Reproducibility helpers: git commit and config hashes attached to every result line."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any


def git_commit(cwd: Path | None = None) -> str | None:
    """Current git commit hash of the project, or None outside a repository."""
    here = cwd or Path(__file__).resolve().parent
    exe = shutil.which("git")
    if exe is None:
        return None
    try:
        proc = subprocess.run(
            [exe, "rev-parse", "HEAD"], cwd=here, capture_output=True, text=True, check=False
        )
    except OSError:
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def config_hash(obj: Any) -> str:
    """SHA-256 of the canonical (sorted-key) JSON of ``obj``."""
    blob = json.dumps(obj, sort_keys=True, default=str).encode()
    return hashlib.sha256(blob).hexdigest()
