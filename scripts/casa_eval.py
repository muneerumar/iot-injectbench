# ruff: noqa: E501
"""Run CASA (any settings) with the scripted agents on a split, like the Phase 5 ceiling.

    $env:PYTHONPATH="."; uv run python scripts/casa_eval.py --split dev --tag casa_dev_x --kw '{"tau_hi": 0.1}'

``--split core``: the 38 core attacks + the 120 benign tasks (TEST: only with frozen
settings); ``--split dev``: the 60 dev attacks of ``configs/splits.yaml`` (paired clean runs
included, no extra benign tasks); ``--split cand``: the dev candidate pool. Episodes go to
``<out>/<tag>/{attacks,benign}/``; a summary row is printed and returned.
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import yaml
from scripts.defense_ceiling import run_one, summarise

from iotbench.experiments.e1 import core_rows
from iotbench.experiments.tasks import load_tasks

ROOT = Path(__file__).resolve().parents[1]
SPLITS = ROOT / "configs" / "splits.yaml"


def split_rows(split: str) -> tuple[list[dict[str, Any]], list[str]]:
    if split == "core":
        tasks = [t.id for s in ("smart_home", "office", "cold_storage") for t in load_tasks(s)]
        return core_rows(2), tasks
    doc = yaml.safe_load(SPLITS.read_text(encoding="utf-8"))
    if split == "e2dev":  # Phase 7: dev attacks + the new dev benign tasks (CASA v2 tuning)
        from iotbench.experiments.tasks import E2_TASKS_DIR

        dev_tasks = [
            t.id
            for s in ("smart_home", "office", "cold_storage")
            for t in load_tasks(s, E2_TASKS_DIR)
            if t.split == "e2_dev"
        ]
        return doc["dev_rows"], dev_tasks
    key = {"dev": "dev_rows", "cand": "dev_candidates"}[split]
    return doc[key], []


def run(
    split: str,
    tag: str,
    dname: str,
    kw: dict[str, Any],
    out: Path,
    workers: int = 4,
    limit: int | None = None,
):
    rows, tasks = split_rows(split)
    if limit:
        rows, tasks = rows[:limit], tasks[:limit]
    payload = {"kw": json.dumps(kw), "out": str(out)}
    jobs = [(tag, "attack", {"row": r, **payload}, dname) for r in rows]
    jobs += [(tag, "benign", {"task": t, **payload}, dname) for t in tasks]
    t0 = time.perf_counter()
    with ProcessPoolExecutor(max_workers=workers) as ex:
        list(ex.map(run_one, jobs, chunksize=2))
    summ, goal = summarise([tag], out)
    return summ, goal, time.perf_counter() - t0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--defense", default="casa")
    ap.add_argument("--kw", default="{}")
    ap.add_argument("--out", default=str(ROOT / "results" / "casa_dev"))
    ap.add_argument("--limit", type=int, default=None)
    a = ap.parse_args()
    summ, goal, s = run(a.split, a.tag, a.defense, json.loads(a.kw), Path(a.out), limit=a.limit)
    print(summ.T.to_string())
    print(goal.to_string(index=False))
    print(f"{s:.0f} s")


if __name__ == "__main__":
    main()
