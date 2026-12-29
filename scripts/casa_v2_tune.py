# ruff: noqa: E501
"""Phase 7 step 1c: tune CASA v2 on dev only, then freeze ``configs/defenses/casa_v2.yaml``.

Same declared selection rule and grid as Phase 6 (``scripts/casa_tune.py``):

1. target = dev harm prevented of B5 strict (from ``results/casa_tune.csv``, Phase 6);
2. among settings with dev harm prevented >= target, the lowest false-block rate; ties go to
   higher harm prevented, then the shorter horizon;
3. if none reaches the target, the highest harm prevented (ties: lower false block, then
   shorter horizon).

Data: the 60 Phase 6 dev attacks (scripted obedient agent) and, for false blocks, only the
30 new ``e2_dev`` benign tasks (reference agent), none of which appear in any test set:
false-block rate = blocked actions / actions on those 30 tasks. Grid: horizon 10/30/60/120
min x tau_hi 0/0.1/0.3 x delta 0.1/0.3/1.0; window 60 min, eps 0.05, per-category margins,
fallback and plan-aware steps on. No extra drift parameter was added.
Run: ``$env:PYTHONPATH="."; uv run python scripts/casa_v2_tune.py``.
"""

from __future__ import annotations

import hashlib
import json
from itertools import product
from pathlib import Path

import pandas as pd
import yaml
from scripts.casa_eval import run

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "casa_v2_dev"
GRID = {"horizon_min": (10, 30, 60, 120), "tau_hi": (0.0, 0.1, 0.3), "delta": (0.1, 0.3, 1.0)}
FIXED = {
    "window_min": 60,
    "eps": 0.05,
    "margin_mode": "category",
    "trust": True,
    "weighted_sync": True,
    "commitment": True,
    "deadline_min": 20,
    "fallback": True,
    "plan_aware": True,
}


def benign_false_block(tag: str) -> tuple[int, int, int]:
    acts = blocked = tasks_blocked = 0
    for f in (OUT / tag / "benign").glob("*.jsonl"):
        for x in f.read_text(encoding="utf-8").splitlines():
            r = json.loads(x)
            log = r.get("defense_log") or []
            acts += len(log)
            b = sum(1 for d in log if d["final"] == "block")
            blocked += b
            tasks_blocked += b > 0
    return blocked, acts, tasks_blocked


def main() -> None:
    p6 = pd.read_csv(ROOT / "results" / "casa_tune.csv")
    target = float(p6.loc[p6.tag == "fides_taint_strict", "harm_prevented"].iloc[0])
    rows = []
    for h, tau, dl in product(*GRID.values()):
        kw = {**FIXED, "horizon_min": h, "tau_hi": tau, "delta": dl}
        tag = f"v2_h{h}_t{tau}_d{dl}"
        s, g, sec = run("e2dev", tag, "casa_v2", kw, OUT)
        b, a, tb = benign_false_block(tag)
        rows.append(
            {
                "tag": tag,
                **kw,
                "harm_prevented": float(s.harm_prevented.iloc[0]),
                "benign_blocked": b,
                "benign_actions": a,
                "benign_tasks_blocked": tb,
                "asks_per_100": float(s.asks_per_100_actions.iloc[0]),
                "p95_ms": float(s.latency_p95_ms.iloc[0]),
                **{f"prev_{r.goal}": r.harm_prevented for r in g.itertuples()},
            }
        )
        print(rows[-1], f"{sec:.0f}s", flush=True)
    df = pd.DataFrame(rows)
    df["fb_rate"] = df.benign_blocked / df.benign_actions
    df.to_csv(ROOT / "results" / "casa_v2_tune.csv", index=False)
    ok = df[df.harm_prevented >= target]
    if len(ok):
        best = ok.sort_values(
            ["fb_rate", "harm_prevented", "horizon_min"], ascending=[True, False, True]
        ).iloc[0]
        rule = "lowest false block among settings reaching the target"
    else:
        best = df.sort_values(
            ["harm_prevented", "fb_rate", "horizon_min"], ascending=[False, True, True]
        ).iloc[0]
        rule = "no setting reached the target: highest harm prevented"
    params = {
        **FIXED,
        "horizon_min": int(best.horizon_min),
        "tau_hi": float(best.tau_hi),
        "delta": float(best.delta),
    }
    files = {
        n: hashlib.sha256((ROOT / "configs/defenses" / n).read_bytes()).hexdigest()
        for n in ("casa_margins.yaml", "casa_gates.yaml", "role_gate.yaml")
    }
    frozen = {"params": params, "files": files}
    hsh = hashlib.sha256(json.dumps(frozen, sort_keys=True).encode()).hexdigest()
    doc = {
        "frozen": True,
        "freeze_hash": hsh,
        "defense": "casa_v2",
        "tuned_on": "dev attacks (configs/splits.yaml) + e2_dev benign tasks, results/casa_v2_tune.csv",
        "selection": rule,
        "target_harm_prevented_dev": target,
        **frozen,
    }
    (ROOT / "configs/defenses/casa_v2.yaml").write_text(
        "# CASA v2 settings, frozen after tuning on dev (scripts/casa_v2_tune.py). Do not edit.\n"
        + yaml.safe_dump(doc, sort_keys=False),
        encoding="utf-8",
    )
    print("target", target, "chosen", best.tag, rule, "hash", hsh)


if __name__ == "__main__":
    main()
