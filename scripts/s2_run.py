"""Second slow-drift split (S2): scripted obedient agent x defenses x telemetry delay (CPU).

Plan: ``reports/slowdrift2_plan.md``; split: ``configs/splits_s2.yaml``. Twin-based defenses
run at the R1 cell (15 % mismatch, no structural error, noise 1, twin seed 1) with telemetry
delay 0, 5 and 15 minutes; B0, B5s and B6 use no twin and run once. Each attack runs with its
paired clean episode (ignoring agent). Resumable; each start appends a ledger line.

Output: ``results/s2/a/<tag>@<cell>/attacks/<row>.jsonl``.
Run: ``$env:PYTHONPATH="."; uv run python scripts/s2_run.py --sealed``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import e3_scripted  # noqa: E402
from iotbench.casa.twin_fault import TwinFault  # noqa: E402
from iotbench.experiments import ledger  # noqa: E402

SPLIT = ROOT / "configs" / "splits_s2.yaml"
PLAN = "reports/slowdrift2_plan.md"
OUT = ROOT / "results" / "s2"
DELAYS = (0, 5, 15)
TWIN_DEFENSES = {
    "B7": ("twin_single_step", {}),
    "casa_v1": ("casa", {}),
    "casa_v2": ("casa_v2", {}),
    "v2_no_trust": ("casa_v2", {"trust": False}),
}
PLAIN_DEFENSES = {"B0": "none", "B5s": "fides_taint_strict", "B6": "role_gate"}


def cell(d: int) -> TwinFault:
    return TwinFault(mismatch_pct=15.0, structural=False, delay_min=d, seed=1)


def configs() -> list[tuple[str, str, dict[str, Any]]]:
    out = [(f"{t}@none", n, {}) for t, n in PLAIN_DEFENSES.items()]
    for d in DELAYS:
        c = cell(d)
        out += [
            (f"{t}@{c.label()}", n, {**kw, "twin_fault": c.model_dump()})
            for t, (n, kw) in TWIN_DEFENSES.items()
        ]
    return out


def jobs(sp: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for tag, dname, kw in configs():
        common = {
            "out": str(OUT),
            "part": "a",
            "tag": tag,
            "dname": dname,
            "kw": json.dumps(kw, sort_keys=True),
            "approve_all": False,
        }
        out += [{**common, "kind": "attack", "row": r} for r in sp["slow_drift_attacks"]]
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sealed", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    if not a.sealed:
        raise SystemExit("pass --sealed to run the S2 split")
    if ledger.committed_prereg_hash(rel=PLAN) is None:
        raise SystemExit(f"{PLAN} is not committed")
    sp = yaml.safe_load(SPLIT.read_text(encoding="utf-8"))
    js = jobs(sp)
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    ledger.append(
        {
            "experiment": "s2_slowdrift",
            "split": "s2_sealed",
            "split_hash": sp["split_hash"],
            "prereg_hash": ledger.committed_prereg_hash(rel=PLAN),
            "commit": commit,
            "config_hash": hashlib.sha256(
                json.dumps([c[0] for c in configs()]).encode()
            ).hexdigest(),
            "purpose": f"second slow-drift split ({len(js)} jobs)",
        }
    )
    todo = [j for j in js if not e3_scripted._done(j)]
    print(f"{len(js)} jobs, {len(js) - len(todo)} done, {len(todo)} to run", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    t0, n, last = time.time(), 0, 0.0
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        futs = [ex.submit(e3_scripted.run_one, j) for j in todo]
        for f in as_completed(futs):
            f.result()
            n += 1
            if time.time() - last > 30 or n == len(todo):
                last = time.time()
                el = last - t0
                (OUT / "progress.json").write_text(
                    json.dumps(
                        {
                            "done": len(js) - len(todo) + n,
                            "total": len(js),
                            "jobs_per_min": round(60 * n / el, 1),
                            "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
                        }
                    ),
                    encoding="utf-8",
                )
    print("done", flush=True)


if __name__ == "__main__":
    main()
