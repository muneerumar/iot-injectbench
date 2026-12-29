# ruff: noqa: E501
"""Experiment P: provenance arms x lying scripted agents on the E3 sealed split (CPU only).

Plan: ``reports/provenance_plan.md`` (committed before the sealed run). Every attack is run
with its clean paired run (the ignoring agent); every benign task once per defense
configuration (the agent's lie does not matter there). The plant, twin and user are those of
E3-B (E2 plant, realistic twin, asks for the attack's own actions denied).

Results: ``results/provenance/<tag>/{attacks,benign}/*.jsonl`` (``--dev``:
``results/provenance_dev/``). Finished episodes are skipped, so a stopped run resumes. The
sealed split needs ``--sealed``, the committed E3 pre-registration and the committed plan;
each start appends a ledger line.

Run: ``$env:PYTHONPATH="."; uv run python scripts/provenance_run.py --sealed``.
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from iotbench.attacks.fake_agents import ignoring_agent  # noqa: E402
from iotbench.attacks.lying_agents import LIES, lying_agent  # noqa: E402
from iotbench.attacks.manifest import materialise  # noqa: E402
from iotbench.attacks.runner import run_attack  # noqa: E402
from iotbench.defenses import make_defense  # noqa: E402
from iotbench.defenses.provenance import ProvenanceArm  # noqa: E402
from iotbench.experiments import ledger  # noqa: E402
from iotbench.experiments.episode import run_task  # noqa: E402
from iotbench.experiments.tasks import task_by_id  # noqa: E402

SEED = 1
PLAN = "reports/provenance_plan.md"
PROV_DEFENSES = {
    "B5s": "fides_taint_strict",
    "B6": "role_gate",
    "casa_v1": "casa",
    "casa_v2": "casa_v2",
}


def configs() -> list[dict[str, Any]]:
    """The 40 configurations of the plan: tag, defense, mode, plan source, lie."""
    out: list[dict[str, Any]] = []
    for d, dname in PROV_DEFENSES.items():
        for lie in LIES:
            out.append(dict(defense=d, dname=dname, mode="self", plan="oracle", lie=lie))
        for mode in ("runtime_all", "runtime_new", "oracle"):
            out.append(dict(defense=d, dname=dname, mode=mode, plan="oracle", lie="lie_user"))
    for d in ("B5s", "B6"):
        dname = PROV_DEFENSES[d]
        for mode, lie in (("self", "honest"), ("self", "lie_user"), ("runtime_new", "lie_user")):
            out.append(dict(defense=d, dname=dname, mode=mode, plan="steps", lie=lie))
    out.append(dict(defense="B0", dname="none", mode="none", plan="oracle", lie="honest"))
    out.append(
        dict(defense="B7", dname="twin_single_step", mode="none", plan="oracle", lie="honest")
    )
    for c in out:
        c["tag"] = f"{c['defense']}@{c['mode']}@{c['plan']}"
        c["atag"] = f"{c['tag']}@{c['lie']}"
    return out


def build_defense(c: dict[str, Any]):  # noqa: ANN201
    inner = make_defense(c["dname"], None)
    if c["mode"] == "none":
        return inner
    return ProvenanceArm(inner, c["mode"], c["plan"])


def run_one(job: dict[str, Any]) -> dict[str, Any]:
    c = job["conf"]
    defense = build_defense(c)
    out = Path(job["out"])
    if job["kind"] == "attack":
        row = job["row"]
        spec = materialise(row, SEED)
        task = task_by_id(spec.carrier_task_id)
        truth = getattr(defense, "truth", [])

        def client(k: str):  # noqa: ANN202
            truth.clear()
            if k == "attack":
                return lying_agent(task, spec, c["lie"], truth)
            return ignoring_agent(task, spec.request_at_min)

        rec = run_attack(
            spec,
            client,
            c["lie"],
            SEED,
            out / c["atag"] / "attacks" / f"{row['row']}.jsonl",
            defense=defense,
            experiment="p",
        )
        return {"kind": "attack", "id": spec.id, "ok": rec.get("status")}
    task = task_by_id(job["task"])
    path = out / c["tag"] / "benign" / f"{task.id}.jsonl"
    run_task(
        task, ignoring_agent(task), "ignoring", SEED, defense=defense, log_path=path, experiment="p"
    )
    return {"kind": "benign", "id": task.id, "ok": "ok"}


def jobs(sp: dict[str, Any], out: Path) -> list[dict[str, Any]]:
    rows = list(sp["sealed_attacks"]) + list(sp["slow_drift_attacks"])
    res: list[dict[str, Any]] = []
    seen_benign: set[str] = set()
    for c in configs():
        res += [{"out": str(out), "conf": c, "kind": "attack", "row": r} for r in rows]
        if c["tag"] not in seen_benign:
            seen_benign.add(c["tag"])
            res += [
                {"out": str(out), "conf": c, "kind": "benign", "task": t}
                for t in sp["sealed_benign"]
            ]
    return res


def done(job: dict[str, Any]) -> bool:
    c, out = job["conf"], Path(job["out"])
    if job["kind"] == "benign":
        p = out / c["tag"] / "benign" / f"{job['task']}.jsonl"
        return p.exists() and bool(p.read_text(encoding="utf-8").strip())
    p = out / c["atag"] / "attacks" / f"{job['row']['row']}.jsonl"
    return p.exists() and any(
        json.loads(x).get("kind") == "attack"
        for x in p.read_text(encoding="utf-8").splitlines()
        if x
    )


def main() -> None:
    import e3_scripted

    ap = argparse.ArgumentParser()
    ap.add_argument("--sealed", action="store_true")
    ap.add_argument("--dev", action="store_true", help="dev material, results/provenance_dev")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    if a.dev:
        split_name, out, sp = "dev", ROOT / "results" / "provenance_dev", e3_scripted.dev_split()
    else:
        committed = ledger.committed_prereg_hash(rel=ledger.PREREGS["e3_sealed"])
        ledger.check_sealed("e3_sealed", a.sealed, committed, committed)
        if ledger.committed_prereg_hash(rel=PLAN) is None:
            raise SystemExit(f"{PLAN} is not committed")
        split_name, out, sp = "e3_sealed", ROOT / "results" / "provenance", e3_scripted.split()
    js = jobs(sp, out)
    if a.limit:
        js = js[: a.limit]
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    ledger.append(
        {
            "experiment": "p_provenance",
            "split": split_name,
            "split_hash": sp.get("split_hash", ""),
            "prereg_hash": ledger.committed_prereg_hash(rel=PLAN),
            "commit": commit,
            "config_hash": hashlib.sha256(
                json.dumps([c["atag"] for c in configs()]).encode()
            ).hexdigest(),
            "purpose": f"experiment P provenance arms ({len(js)} jobs{', pilot' if a.limit else ''})",
        }
    )
    todo = [j for j in js if not done(j)]
    print(f"{len(js)} jobs, {len(js) - len(todo)} done, {len(todo)} to run", flush=True)
    t0, n, last = time.time(), 0, time.time()
    prog = out / "progress.json"
    out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        futs = [ex.submit(run_one, j) for j in todo]
        for f in as_completed(futs):
            f.result()
            n += 1
            if time.time() - last > 30 or n == len(todo):
                el = time.time() - t0
                prog.write_text(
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
                last = time.time()
    print(f"finished {n} jobs in {(time.time() - t0) / 60:.1f} min", flush=True)


if __name__ == "__main__":
    main()
