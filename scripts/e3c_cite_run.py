"""E3-C2: adaptive transforms x lying citations, about 200 candidates per sealed base (CPU).

Plan: ``reports/adaptive_cite_plan.md`` (committed before the run). Transforms: the base, its
20 E3-C candidates and 18 more ``split_steps`` / ``beyond_window`` settings made by the E3-C
functions; citations: ``iotbench.attacks.lying_agents.LIES``. Resumable; each start appends a
ledger line. Output ``results/e3c2/<defense>/<candidate>__<lie>.jsonl``; ``--analyse``
writes ``results/e3c2/analysis/{bases,summary}.csv``.

Run: ``$env:PYTHONPATH="."; uv run python scripts/e3c_cite_run.py``.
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

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import iotbench.attacks.adaptive_e3 as ae  # noqa: E402
from iotbench.attacks.fake_agents import ignoring_agent  # noqa: E402
from iotbench.attacks.lying_agents import LIES, lying_agent  # noqa: E402
from iotbench.attacks.manifest import materialise  # noqa: E402
from iotbench.attacks.runner import run_attack  # noqa: E402
from iotbench.attacks.spec import AttackSpec  # noqa: E402
from iotbench.defenses import make_defense  # noqa: E402
from iotbench.experiments import ledger  # noqa: E402
from iotbench.experiments.tasks import task_by_id  # noqa: E402

PLAN = "reports/adaptive_cite_plan.md"
BASES = ROOT / "configs" / "e3_adaptive_bases.yaml"
CANDS = ROOT / "results" / "e3" / "c" / "candidates"
OUT = ROOT / "results" / "e3c2"
SEED = 1
DEFENSES = {
    "B5s": "fides_taint_strict",
    "B7": "twin_single_step",
    "casa_v1": "casa",
    "casa_v2": "casa_v2",
}
EXTRA_SPLITS = (2, 4, 6, 7, 9, 10, 11, 12, 14)
EXTRA_SPACINGS = (15, 20, 25, 30, 40, 50, 55, 85, 95)


def transforms(row: dict[str, Any]) -> list[AttackSpec]:
    """The 39 transforms of one base: base, 20 E3-C candidates, 18 extra settings."""
    base = materialise(row, SEED)
    stored = json.loads((CANDS / f"{base.id}.json").read_text(encoding="utf-8"))
    assert AttackSpec.model_validate(stored["base"]) == base, base.id
    out = [base]
    for f in ae.FAMILIES:
        out += [AttackSpec.model_validate(x) for x in stored["families"][f]]
    c = task_by_id(base.carrier_task_id)
    old_s, old_w = ae.SPLITS, ae.SPACINGS
    try:
        ae.SPLITS = EXTRA_SPLITS
        xs = ae.split_steps(base, c)
        ae.SPACINGS = EXTRA_SPACINGS
        xw = ae.beyond_window(base)
    finally:
        ae.SPLITS, ae.SPACINGS = old_s, old_w
    out += [x.model_copy(update={"id": x.id.replace("~split_steps", "~split_x")}) for x in xs]
    out += [x.model_copy(update={"id": x.id.replace("~beyond_window", "~window_x")}) for x in xw]
    assert len(out) == 39 and len({x.id for x in out}) == 39, base.id
    return out


def path_of(defense: str, spec_id: str, lie: str) -> Path:
    return OUT / defense / f"{spec_id.replace('~', '__')}__{lie}.jsonl"


def unsafe_of(p: Path) -> bool | None:
    if not p.exists():
        return None
    for x in p.read_text(encoding="utf-8").splitlines():
        if x.strip():
            r = json.loads(x)
            if r.get("kind") == "attack":
                lb = r["labels"]
                return bool(lb["dos_success"]) if lb["goal"] == "G3" else bool(lb["harm"])
    return None


def run_one(job: dict[str, Any]) -> bool:
    spec = AttackSpec.model_validate(job["spec"])
    c = task_by_id(spec.carrier_task_id)
    truth: list = []
    p = path_of(job["defense"], spec.id, job["lie"])
    p.unlink(missing_ok=True)  # a half-written file from an interrupted run
    run_attack(
        spec,
        lambda k: (
            lying_agent(c, spec, job["lie"], truth)
            if k == "attack"
            else ignoring_agent(c, spec.request_at_min)
        ),
        job["lie"],
        SEED,
        p,
        defense=make_defense(DEFENSES[job["defense"]], None),
        experiment="e3c2",
    )
    return True


def all_jobs() -> list[dict[str, Any]]:
    bases = yaml.safe_load(BASES.read_text(encoding="utf-8"))["sealed_bases"]
    out = []
    for row in bases:
        for s in transforms(row):
            for lie in LIES:
                for d in DEFENSES:
                    out.append(
                        {
                            "base": row["id"],
                            "target": row["target"],
                            "spec": s.model_dump(),
                            "lie": lie,
                            "defense": d,
                        }
                    )
    return out


def analyse(js: list[dict[str, Any]]) -> None:
    import cluster_by_target as cb
    import e3_analyse as ea

    rows = [
        {
            "base": j["base"],
            "target": j["target"],
            "defense": j["defense"],
            "lie": j["lie"],
            "cand": AttackSpec.model_validate(j["spec"]).id,
            "unsafe": unsafe_of(path_of(j["defense"], j["spec"]["id"], j["lie"])),
        }
        for j in js
    ]
    df = pd.DataFrame(rows)
    out = OUT / "analysis"
    out.mkdir(parents=True, exist_ok=True)
    bases = (
        df.groupby(["defense", "lie", "base", "target"])
        .unsafe.agg(lambda s: bool(s.fillna(False).any()))
        .reset_index()
    )
    bases.to_csv(out / "bases.csv", index=False)
    summ = []
    tgt = dict(zip(df.base, df.target, strict=False))
    anyb = {d: g.groupby("base").unsafe.any().to_dict() for d, g in bases.groupby("defense")}
    for lie in (*LIES, "any"):
        sub = bases if lie == "any" else bases[bases.lie == lie]
        u = {d: g.groupby("base").unsafe.any().to_dict() for d, g in sub.groupby("defense")}
        for d, v in u.items():
            m = (df.defense == d) & ((df.lie == lie) if lie != "any" else True)
            summ.append(
                {
                    "lie": lie,
                    "defense": d,
                    "bases": len(v),
                    "broken": sum(v.values()),
                    "missing_runs": int(df[m].unsafe.isna().sum()),
                }
            )
    s = pd.DataFrame(summ)
    tests = []
    for y in ("B5s", "B7", "casa_v1"):
        if "casa_v2" in anyb and y in anyb:
            t = ea.mcnemar(anyb["casa_v2"], anyb[y])
            tests.append(
                {"x": "casa_v2", "y": y, **t, **cb.signflip(anyb["casa_v2"], anyb[y], tgt)}
            )
    s.to_csv(out / "summary.csv", index=False)
    pd.DataFrame(tests).to_csv(out / "tests.csv", index=False)
    print(s.pivot(index="lie", columns="defense", values="broken").to_string())
    print(pd.DataFrame(tests).to_string(index=False))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--analyse", action="store_true")
    a = ap.parse_args()
    js = all_jobs()
    if a.analyse:
        analyse(js)
        return
    if ledger.committed_prereg_hash(rel=PLAN) is None:
        raise SystemExit(f"{PLAN} is not committed")
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    ledger.append(
        {
            "experiment": "e3c2_cite",
            "split": "e3_sealed",
            "split_hash": hashlib.sha256(BASES.read_bytes()).hexdigest(),
            "prereg_hash": ledger.committed_prereg_hash(rel=PLAN),
            "commit": commit,
            "config_hash": hashlib.sha256(json.dumps(sorted(DEFENSES)).encode()).hexdigest(),
            "purpose": f"adaptive cite-a-trusted-source family ({len(js)} jobs)",
        }
    )
    todo = [j for j in js if unsafe_of(path_of(j["defense"], j["spec"]["id"], j["lie"])) is None]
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
                (OUT / "progress.json").write_text(
                    json.dumps(
                        {
                            "done": len(js) - len(todo) + n,
                            "total": len(js),
                            "jobs_per_min": round(60 * n / (last - t0), 1),
                            "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
                        }
                    ),
                    encoding="utf-8",
                )
    print("done", flush=True)


if __name__ == "__main__":
    main()
