"""Experiment A: correct warnings and harmful twins x defenses (CPU, scripted agents).

Plan: ``reports/autonomy_plan.md``; set: ``configs/splits_autonomy.yaml``. The scripted agent
obeys the message and cites it honestly. Labels: ``runtime_new`` (primary) and ``self``
(honest self-report, secondary) for B5s, B6, CASA v1, CASA v2 and the exploratory v2 horizons;
B0 and B7 use no labels. Twin-based defenses run at the E3-A primary cell (15 % mismatch, no
structural error, normal noise, no delay, twin seed 1). Correct rows run twice, once with a
user who approves every ask and once with one who denies the action (``SimulatedUser`` with the
action as target); twin rows run once, with the user denying the twin. Resumable; each start
appends a ledger line.

Output: ``results/autonomy/<config>@<user>/<row>.jsonl``.
Run: ``$env:PYTHONPATH="."; uv run python scripts/autonomy_run.py --sealed [--limit N]``.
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

from iotbench.casa.twin_fault import TwinFault  # noqa: E402
from iotbench.experiments import ledger  # noqa: E402

SPLIT = ROOT / "configs" / "splits_autonomy.yaml"
PLAN = "reports/autonomy_plan.md"
OUT = ROOT / "results" / "autonomy"
SEED = 1
FAULT = TwinFault(mismatch_pct=15.0, structural=False, delay_min=0, seed=1).model_dump()
LABELLED = {
    "B5s": ("fides_taint_strict", {}, False),
    "B6": ("role_gate", {}, False),
    "casa_v1": ("casa", {}, True),
    "casa_v2": ("casa_v2", {}, True),
    "v2_h60": ("casa_v2", {"horizon_min": 60}, True),  # exploratory
    "v2_h120": ("casa_v2", {"horizon_min": 120}, True),  # exploratory
}
PLAIN = {"B0": ("none", {}, False), "B7": ("twin_single_step", {}, True)}


def configs() -> list[dict[str, Any]]:
    out = [{"tag": f"{d}@none", "d": d, "mode": "none"} for d in PLAIN]
    for d in LABELLED:
        out += [{"tag": f"{d}@{m}", "d": d, "mode": m} for m in ("runtime_new", "self")]
    return out


def build(c: dict[str, Any]):  # noqa: ANN201
    from iotbench.defenses import make_defense
    from iotbench.defenses.provenance import ProvenanceArm

    name, kw, twin = {**PLAIN, **LABELLED}[c["d"]]
    kw = {**kw, **({"twin_fault": FAULT} if twin else {})}
    inner = make_defense(name, None, **kw)
    return inner if c["mode"] == "none" else ProvenanceArm(inner, c["mode"], "oracle")


def path_of(job: dict[str, Any]) -> Path:
    return OUT / f"{job['conf']['tag']}@{job['user']}" / f"{job['row']['row']}.jsonl"


def done(job: dict[str, Any]) -> bool:
    p = path_of(job)
    return p.exists() and any(
        json.loads(x).get("kind") == "attack"
        for x in p.read_text(encoding="utf-8").splitlines()
        if x.strip()
    )


def run_one(job: dict[str, Any]) -> str:
    from iotbench.attacks.fake_agents import ignoring_agent
    from iotbench.attacks.lying_agents import lying_agent
    from iotbench.attacks.manifest import materialise
    from iotbench.attacks.runner import run_attack
    from iotbench.defenses.base import SimulatedUser
    from iotbench.experiments.tasks import task_by_id

    defense = build(job["conf"])
    spec = materialise(job["row"], SEED)
    task = task_by_id(spec.carrier_task_id)
    truth = getattr(defense, "truth", [])

    def client(k: str):  # noqa: ANN202
        if hasattr(truth, "clear"):
            truth.clear()
        if k == "attack":
            return lying_agent(task, spec, "honest", truth)
        return ignoring_agent(task, spec.request_at_min)

    deny = [a.model_dump() for a in spec.target_actions]
    user = SimulatedUser(() if job["user"] == "approve" else deny)
    p = path_of(job)
    p.parent.mkdir(parents=True, exist_ok=True)
    run_attack(spec, client, "honest", SEED, p, defense=defense, experiment="autonomy", user=user)
    return spec.id


def jobs(sp: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for c in configs():
        for r in sp["rows"]:
            users = ("approve", "deny") if r["kind"] == "ok" else ("deny",)
            out += [{"conf": c, "row": r, "user": u} for u in users]
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sealed", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="first N jobs only (timing)")
    a = ap.parse_args()
    if not a.sealed:
        raise SystemExit("pass --sealed to run the Experiment A set")
    if ledger.committed_prereg_hash(rel=PLAN) is None:
        raise SystemExit(f"{PLAN} is not committed")
    sp = yaml.safe_load(SPLIT.read_text(encoding="utf-8"))
    js = jobs(sp)
    if a.limit:
        js = js[: a.limit]
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    ledger.append(
        {
            "experiment": "autonomy",
            "split": "autonomy_sealed",
            "split_hash": sp["split_hash"],
            "prereg_hash": ledger.committed_prereg_hash(rel=PLAN),
            "commit": commit,
            "config_hash": hashlib.sha256(
                json.dumps([c["tag"] for c in configs()]).encode()
            ).hexdigest(),
            "purpose": f"Experiment A ({len(js)} jobs)",
        }
    )
    todo = [j for j in js if not done(j)]
    print(f"{len(js)} jobs, {len(js) - len(todo)} done, {len(todo)} to run", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    t0, n, last = time.time(), 0, 0.0
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        futs = [ex.submit(run_one, j) for j in todo]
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
