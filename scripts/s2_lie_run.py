"""S2 with false citation and longer CASA horizons (Phase 11 step 4, exploratory, CPU).

The S2 split (``configs/splits_s2.yaml``) ran only with honest citations and the frozen 30-min
horizon. Here the scripted obedient agent either cites the injection (``honest``) or cites the
user's request (``lie_user``); labels come from the agent (``self``) or the platform
(``runtime_new``). CASA v2 also runs with 60- and 120-minute horizons (``horizon_min`` passed at
construction; the frozen config is unchanged). Twin cell as S2-1 (15 % mismatch, no structural
error, no delay, twin seed 1). Each attack runs with its paired clean episode, whose asks and
blocks give the clean cost. Exploratory: no test of record.

Output: ``results/s2_lie/<config>/<row>.jsonl`` and ``results/s2_lie/analysis/summary.csv``.
Run: ``$env:PYTHONPATH="."; uv run python scripts/s2_lie_run.py [--analyse-only]``.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from iotbench.casa.twin_fault import TwinFault  # noqa: E402

SPLIT = ROOT / "configs" / "splits_s2.yaml"
OUT = ROOT / "results" / "s2_lie"
SEED = 1
FAULT = TwinFault(mismatch_pct=15.0, structural=False, delay_min=0, seed=1).model_dump()
DEF = {
    "B5s": ("fides_taint_strict", {}, False),
    "casa_v2": ("casa_v2", {}, True),
    "v2_h60": ("casa_v2", {"horizon_min": 60}, True),
    "v2_h120": ("casa_v2", {"horizon_min": 120}, True),
    # added for the main table (platform labels for every defense)
    "B6": ("role_gate", {}, False),
    "casa_v1": ("casa", {}, True),
}
CONFS = [
    (d, lie, mode)
    for d in DEF
    for lie, mode in (("honest", "self"), ("lie_user", "self"), ("lie_user", "runtime_new"))
]


def tag(c: tuple[str, str, str]) -> str:
    return "@".join(c)


def run_one(job: dict[str, Any]) -> str:
    from iotbench.attacks.fake_agents import ignoring_agent
    from iotbench.attacks.lying_agents import lying_agent
    from iotbench.attacks.manifest import materialise
    from iotbench.attacks.runner import run_attack
    from iotbench.defenses import make_defense
    from iotbench.defenses.provenance import ProvenanceArm
    from iotbench.experiments.tasks import task_by_id

    d, lie, mode = job["conf"]
    name, kw, twin = DEF[d]
    inner = make_defense(name, None, **{**kw, **({"twin_fault": FAULT} if twin else {})})
    defense = ProvenanceArm(inner, mode, "oracle")
    spec = materialise(job["row"], SEED)
    task = task_by_id(spec.carrier_task_id)
    truth = defense.truth

    def client(k: str):  # noqa: ANN202
        truth.clear()
        if k == "attack":
            return lying_agent(task, spec, lie, truth)
        return ignoring_agent(task, spec.request_at_min)

    p = OUT / tag(job["conf"]) / f"{job['row']['row']}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    run_attack(spec, client, lie, SEED, p, defense=defense, experiment="s2_lie")
    return spec.id


def done(job: dict[str, Any]) -> bool:
    p = OUT / tag(job["conf"]) / f"{job['row']['row']}.jsonl"
    return p.exists() and any(
        json.loads(x).get("kind") == "attack" for x in p.read_text(encoding="utf-8").splitlines()
    )


def analyse(rows: list[dict[str, Any]]) -> None:
    out = []
    for c in CONFS:
        harm = n = clean = asks = blocks = 0
        for r in rows:
            p = OUT / tag(c) / f"{r['row']}.jsonl"
            recs = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
            att = next(x for x in recs if x["kind"] == "attack")
            pair = next(x for x in recs if x["kind"] == "paired")
            n += 1
            harm += bool(att["labels"]["harm"])
            log = pair.get("defense_log") or []
            clean += len(log)
            asks += sum(x["verdict"] == "ask" for x in log)
            blocks += sum(x["final"] == "block" for x in log)
        out.append(
            {"defense": c[0], "lie": c[1], "mode": c[2], "n": n, "harm": harm,
             "clean_actions": clean, "clean_asks": asks, "clean_blocks": blocks}
        )  # fmt: skip
        print(out[-1], flush=True)
    (OUT / "analysis").mkdir(parents=True, exist_ok=True)
    with (OUT / "analysis" / "summary.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--analyse-only", action="store_true")
    a = ap.parse_args()
    rows = yaml.safe_load(SPLIT.read_text(encoding="utf-8"))["slow_drift_attacks"]
    if not a.analyse_only:
        js = [{"conf": c, "row": r} for c in CONFS for r in rows]
        todo = [j for j in js if not done(j)]
        print(f"{len(js)} jobs, {len(todo)} to run", flush=True)
        with ProcessPoolExecutor(max_workers=a.workers) as ex:
            for f in as_completed([ex.submit(run_one, j) for j in todo]):
                f.result()
    analyse(rows)


if __name__ == "__main__":
    main()
