"""Test ledger: an append-only record of every run on a test or sealed split.

``results/test_ledger.jsonl`` gets one line per run: time, git commit, config hashes, split
name and hash, and purpose. A run on a *sealed* split is refused unless the caller passes
``sealed=True`` and the SHA-256 of the committed pre-registration
(``reports/e2_preregistration.md`` as stored in git HEAD), so nothing can look at the sealed
split before the analysis plan is fixed.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
LEDGER = ROOT / "results" / "test_ledger.jsonl"
PREREG = "reports/e2_preregistration.md"
#: sealed split -> the pre-registration that must be committed before it is opened
PREREGS = {"e2_sealed": PREREG, "e3_sealed": "reports/e3_preregistration.md"}
SEALED_SPLITS = tuple(PREREGS)


class LedgerRefusalError(RuntimeError):
    """A sealed split was requested without the flag or the committed pre-registration."""


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def committed_prereg_hash(root: Path = ROOT, rel: str = PREREG) -> str | None:
    """SHA-256 of the pre-registration as committed in HEAD (None if not committed)."""
    try:
        blob = subprocess.run(
            ["git", "show", f"HEAD:{rel}"], cwd=root, capture_output=True, check=True
        ).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    return hashlib.sha256(blob.replace(b"\r\n", b"\n")).hexdigest()


def check_sealed(
    split: str,
    sealed: bool,
    prereg_hash: str | None,
    committed: str | None = None,
) -> None:
    """Raise :class:`LedgerRefusalError` unless a sealed split is opened properly."""
    if split not in SEALED_SPLITS:
        return
    if not sealed:
        raise LedgerRefusalError(f"split {split!r} is sealed: pass --sealed")
    rel = PREREGS[split]
    committed = committed_prereg_hash(rel=rel) if committed is None else committed
    if committed is None:
        raise LedgerRefusalError(f"{rel} is not committed")
    if prereg_hash != committed:
        raise LedgerRefusalError("the pre-registration hash does not match the committed file")


def append(entry: dict[str, Any], path: Path = LEDGER) -> dict[str, Any]:
    """Append one ledger line (adds the time if missing); never rewrites earlier lines."""
    e = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(e, sort_keys=False) + "\n")
    return e


def read(path: Path = LEDGER) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
