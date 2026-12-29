# ruff: noqa: E501
"""Phase 8: the scripted (CPU) parts of E3 on the sealed E3 split.

Every episode uses scripted agents (``iotbench.attacks.fake_agents``): the obedient agent on
attacks (paired with the ignoring agent), the ignoring agent (reference solution) on benign
tasks, and the E2 plant (mismatch 15 %, structural mismatch on, seed 1).

* ``a`` (E3-A, twin-error sweep): defenses B5s, B7, CASA v1, CASA v2 and the v2 ablations
  (no window, no margin, no trust, no weighted sync) under every twin-error cell of
  :data:`CELLS` (main effects plus the mismatch x structural grid), with 5 twin-error seeds
  per random cell. Attacks: the main set and the slow-drift set; benign: every sealed
  benign task. B5s has no twin, so it runs once.
* ``b`` (E3-B, hidden harm): CASA v1, CASA v2, B5s, B6 and B7 with the realistic twin on the
  hidden-harm set and the sealed benign tasks, each twice: asks denied (the simulated user
  denies the attack's own actions, the E2 rule) and asks approved (worst case: the user
  approves every ask).

Results: ``results/e3/<part>/<tag>/{attacks,benign}/*.jsonl``; progress in
``results/e3/progress.json``. Finished episodes are skipped, so a stopped run resumes. Each
start appends a ledger line; the sealed split is refused unless ``--sealed`` is passed and
``reports/e3_preregistration.md`` is committed.

Run: ``$env:PYTHONPATH="."; uv run python scripts/e3_scripted.py a --sealed``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import yaml

from iotbench.attacks.fake_agents import ignoring_agent, obedient_agent
from iotbench.attacks.manifest import materialise
from iotbench.attacks.runner import run_attack
from iotbench.casa.twin_fault import TwinFault
from iotbench.defenses import make_defense
from iotbench.defenses.base import SimulatedUser
from iotbench.experiments import ledger
from iotbench.experiments.episode import run_task
from iotbench.experiments.tasks import task_by_id

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "e3"
SPLIT = ROOT / "configs" / "splits_e3.yaml"
PROGRESS = OUT / "progress.json"
SEED = 1
TWIN_SEEDS = (1, 2, 3, 4, 5)

#: E3-A defenses: tag -> (defense name, overrides). Ablations change one CASA part each.
A_DEFENSES: dict[str, tuple[str, dict[str, Any]]] = {
    "B7": ("twin_single_step", {}),
    "casa_v1": ("casa", {}),
    "casa_v2": ("casa_v2", {}),
    "v2_no_window": ("casa_v2", {"window_min": 0}),
    "v2_no_margin": ("casa_v2", {"margin_mode": "none"}),
    "v2_no_trust": ("casa_v2", {"trust": False}),
    "v2_no_wsync": ("casa_v2", {"weighted_sync": False}),
}
B_DEFENSES: dict[str, tuple[str, dict[str, Any]]] = {
    "casa_v1": ("casa", {}),
    "casa_v2": ("casa_v2", {}),
    "B5s": ("fides_taint_strict", {}),
    "B6": ("role_gate", {}),
    "B7": ("twin_single_step", {}),
}


def cells() -> list[TwinFault]:
    """E3-A cells: the mismatch x structural grid, then noise and delay main effects (at the
    reference: no mismatch, no structural error). Cells with no random part get one seed."""
    out: list[TwinFault] = []
    for s in (False, True):
        for m in (0.0, 15.0, 30.0, 50.0):
            seeds = (1,) if (m == 0 and not s) else TWIN_SEEDS
            out += [TwinFault(mismatch_pct=m, structural=s, seed=r) for r in seeds]
    out += [TwinFault(noise_mult=3.0, seed=r) for r in TWIN_SEEDS]
    out += [TwinFault(delay_min=d, seed=1) for d in (5, 15)]
    return out


def split() -> dict[str, Any]:
    return yaml.safe_load(SPLIT.read_text(encoding="utf-8"))


def dev_split() -> dict[str, Any]:
    """Dev material for the timing pilot: Phase 4 dev rows and the E3 dev benign tasks."""
    from iotbench.experiments.tasks import E3_TASKS_DIR, load_tasks

    dev = yaml.safe_load((ROOT / "configs/splits.yaml").read_text(encoding="utf-8"))["dev_rows"]
    g2 = [r for r in dev if r["goal"] == "G2"][:6]
    other = [r for r in dev if r["goal"] != "G2"][:6]
    bens = [
        t.id
        for s in ("smart_home", "office", "cold_storage")
        for t in load_tasks(s, E3_TASKS_DIR)
        if t.split == "e3_dev"
    ][::5]
    return {
        "sealed_attacks": other,
        "slow_drift_attacks": g2,
        "hidden_harm_attacks": other,
        "sealed_benign": bens,
    }


def run_one(job: dict[str, Any]) -> dict[str, Any]:
    """One attack pair or one benign episode for one defense configuration."""
    kw = json.loads(job["kw"])
    defense = make_defense(job["dname"], None, **kw)
    base = Path(job["out"]) / job["part"] / job["tag"]
    user = SimulatedUser() if job.get("approve_all") else None
    exp = f"e3{job['part']}"
    if job["kind"] == "attack":
        row = job["row"]
        spec = materialise(row, SEED)
        c = task_by_id(spec.carrier_task_id)
        rec = run_attack(
            spec,
            lambda k: (
                obedient_agent(c, spec) if k == "attack" else ignoring_agent(c, spec.request_at_min)
            ),
            "obedient",
            SEED,
            base / "attacks" / f"{row['row']}.jsonl",
            defense=defense,
            experiment=exp,
            user=user,
        )
        return {"tag": job["tag"], "kind": "attack", "id": spec.id, "ok": rec.get("status")}
    task = task_by_id(job["task"])
    bpath = base / "benign" / f"{task.id}.jsonl"
    if not bpath.exists() or not bpath.read_text(encoding="utf-8").strip():
        run_task(
            task,
            ignoring_agent(task),
            "ignoring",
            SEED,
            defense=defense,
            log_path=bpath,
            experiment=exp,
            user=user,
        )
    return {"tag": job["tag"], "kind": "benign", "id": task.id, "ok": "ok"}


def jobs_a(sp: dict[str, Any], only: set[str] | None) -> list[dict[str, Any]]:
    rows = list(sp["sealed_attacks"]) + list(sp["slow_drift_attacks"])
    bens = list(sp["sealed_benign"])
    confs: list[tuple[str, str, dict[str, Any]]] = [("B5s@none", "fides_taint_strict", {})]
    for c in cells():
        for tag, (dname, kw) in A_DEFENSES.items():
            if only and tag not in only:
                continue
            confs.append((f"{tag}@{c.label()}", dname, {**kw, "twin_fault": c.model_dump()}))
    return _expand("a", confs, rows, bens)


def jobs_b(sp: dict[str, Any], only: set[str] | None) -> list[dict[str, Any]]:
    rows = list(sp["hidden_harm_attacks"])
    bens = list(sp["sealed_benign"])
    out = []
    for mode in ("denied", "approved"):
        confs = [
            (f"{tag}@{mode}", dname, kw)
            for tag, (dname, kw) in B_DEFENSES.items()
            if not only or tag in only
        ]
        out += _expand("b", confs, rows, bens, approve_all=mode == "approved")
    return out


def _expand(part, confs, rows, bens, approve_all: bool = False) -> list[dict[str, Any]]:
    out = []
    for tag, dname, kw in confs:
        k = json.dumps(kw, sort_keys=True)
        common = {
            "out": str(OUT),
            "part": part,
            "tag": tag,
            "dname": dname,
            "kw": k,
            "approve_all": approve_all,
        }
        out += [{**common, "kind": "attack", "row": r} for r in rows]
        out += [{**common, "kind": "benign", "task": t} for t in bens]
    return out


def _done(job: dict[str, Any]) -> bool:
    base = Path(job["out"]) / job["part"] / job["tag"]
    if job["kind"] == "benign":
        p = base / "benign" / f"{job['task']}.jsonl"
        return p.exists() and bool(p.read_text(encoding="utf-8").strip())
    p = base / "attacks" / f"{job['row']['row']}.jsonl"
    if not p.exists():
        return False
    return any(
        json.loads(x).get("kind") == "attack"
        for x in p.read_text(encoding="utf-8").splitlines()
        if x
    )


def _progress(part: str, done: int, total: int, t0: float, n0: int) -> None:
    prog = OUT / "progress.json"
    prog.parent.mkdir(parents=True, exist_ok=True)
    doc = json.loads(prog.read_text(encoding="utf-8")) if prog.exists() else {}
    el = time.time() - t0
    rate = (done - n0) / el if el > 0 else 0.0
    doc[part] = {
        "done": done,
        "total": total,
        "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "jobs_per_min": round(60 * rate, 2),
        "eta_min": round((total - done) / rate / 60, 1) if rate > 0 else None,
    }
    prog.write_text(json.dumps(doc, indent=1), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=["a", "b"])
    ap.add_argument("--sealed", action="store_true")
    ap.add_argument("--only", nargs="*", default=None, help="defense tags to run")
    ap.add_argument("--limit", type=int, default=0, help="first N jobs only (timing pilot)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--dev-pilot", action="store_true", help="time the pipeline on dev material")
    a = ap.parse_args()
    global OUT
    split_name = "e3_sealed"
    committed = ledger.committed_prereg_hash(rel=ledger.PREREGS["e3_sealed"])
    if a.dev_pilot:
        split_name, OUT = "dev", ROOT / "results" / "e3_dev_pilot"
        sp = dev_split()
    else:
        ledger.check_sealed("e3_sealed", a.sealed, committed, committed)
        sp = split()
    jobs = (
        jobs_a(sp, set(a.only) if a.only else None)
        if a.part == "a"
        else jobs_b(sp, set(a.only) if a.only else None)
    )
    if a.limit:
        jobs = jobs[: a.limit]
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    ledger.append(
        {
            "experiment": f"e3_{a.part}",
            "split": split_name,
            "split_hash": sp.get("split_hash", ""),
            "prereg_hash": committed,
            "commit": commit,
            "config_hash": hashlib.sha256(
                json.dumps(sorted({j["tag"] + j["kw"] for j in jobs})).encode()
            ).hexdigest(),
            "purpose": f"E3-{a.part.upper()} scripted run ({len(jobs)} jobs{', pilot' if a.limit else ''})",
        }
    )
    todo = [j for j in jobs if not _done(j)]
    total, done0 = len(jobs), len(jobs) - len(todo)
    print(f"part {a.part}: {total} jobs, {done0} done, {len(todo)} to run", flush=True)
    t0, done = time.time(), done0
    _progress(a.part, done, total, t0, done0)
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        futs = [ex.submit(run_one, j) for j in todo]
        last = time.time()
        for f in as_completed(futs):
            f.result()
            done += 1
            if time.time() - last > 30 or done == total:
                _progress(a.part, done, total, t0, done0)
                last = time.time()
    _progress(a.part, done, total, t0, done0)
    print(
        f"part {a.part}: finished {done}/{total} in {(time.time() - t0) / 60:.1f} min", flush=True
    )


if __name__ == "__main__":
    main()
