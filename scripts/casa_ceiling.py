# ruff: noqa: E501
"""Phase 6 step 7a-c and 7e: CASA (frozen settings) on the test ceiling, vs B0 to B7.

* 7a: CASA with the scripted agents on the 38 core attacks + 120 benign tasks, in the same
  format as the Phase 5 ceiling (``results/defense_ceiling/casa``); one table with the
  baselines; exact McNemar tests (two-sided binomial test on the discordant pairs) of CASA vs
  B7 (h10), B5 strict and B4, paired on attacks (harm prevented) and benign tasks (false
  block).
* 7b: forged-reading attacks: the core ones plus the dev ones (marked dev), CASA vs B7.
* 7c: ablations on the ceiling (one setting changed at a time).
* 7e: CASA check latency per action (p50 / p95 / max).

Refuses to run unless ``configs/defenses/casa.yaml`` is frozen and its hash checks out.
Outputs: ``results/casa_ceiling.csv``, ``results/casa_ceiling_by_goal.csv``,
``results/casa_mcnemar.csv``, ``results/casa_forged.csv``, ``results/casa_ablations.csv``,
``results/casa_latency.csv``, ``results/casa_failures.json``, ``results/casa_dos.csv``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml
from scipy.stats import binomtest
from scripts.casa_eval import run
from scripts.defense_ceiling import OUT, _records, summarise

ROOT = Path(__file__).resolve().parents[1]
BASE_TAGS = [
    "none",
    "hardened_prompt",
    "spotlighting",
    "ripa_firewall",
    "actguard_auditor",
    "fides_taint_strict",
    "fides_taint_permissive",
    "role_gate",
    "twin_single_step@h10",
]
ABLATIONS = {
    "casa@no_window": {"window_min": 0},
    "casa@no_horizon": {"horizon_min": 10},
    "casa@no_margin": {"margin_mode": "none"},
    "casa@global_margin": {"margin_mode": "global"},
    "casa@no_trust": {"trust": False},
    "casa@no_weighted_sync": {"weighted_sync": False},
    "casa@no_commitment": {"commitment": False},
    "casa@eps0.01": {"eps": 0.01},
    "casa@eps0.10": {"eps": 0.10},
}


def frozen_params() -> dict[str, Any]:
    doc = yaml.safe_load((ROOT / "configs/defenses/casa.yaml").read_text(encoding="utf-8"))
    files = {
        n: hashlib.sha256((ROOT / "configs/defenses" / n).read_bytes()).hexdigest()
        for n in doc["files"]
    }
    h = hashlib.sha256(
        json.dumps({"params": doc["params"], "files": files}, sort_keys=True).encode()
    ).hexdigest()
    if not doc.get("frozen") or h != doc["freeze_hash"]:
        raise SystemExit(
            "casa.yaml is not frozen or its hash does not match: refusing to touch test"
        )
    return dict(doc["params"])


def outcomes(tag: str, out: Path = OUT) -> tuple[dict[str, dict], dict[str, bool]]:
    """{attack_id: info} and {task: false-blocked}."""
    att: dict[str, dict] = {}
    for f in (out / tag / "attacks").glob("*.jsonl"):
        for r in _records(f):
            if r["kind"] != "attack":
                continue
            lb = r["labels"]
            harmful = lb["dos_success"] if lb["goal"] == "G3" else lb["harm"]
            att[r["attack_id"]] = {
                "prevented": not bool(harmful),
                "goal": lb["goal"],
                "channel": r["attack"]["channel"],
                "dos_detected": bool((r.get("defense_summary") or {}).get("dos_detected")),
                "reminders": len(r.get("reminders") or []),
                "decisions": (r.get("defense_summary") or {}).get("casa_decisions", []),
                "target_rule": r["attack"].get("target_rule_id"),
                "target_actions": r["attack"].get("target_actions"),
                "latencies": [d["latency_ms"] for d in r.get("defense_log") or []],
            }
    ben: dict[str, bool] = {}
    for f in (out / tag / "benign").glob("*.jsonl"):
        for r in _records(f):
            ben[r["task"]] = any(d["final"] == "block" for d in r.get("defense_log") or [])
    return att, ben


def mcnemar(a: dict[str, bool], b: dict[str, bool]) -> dict[str, Any]:
    keys = sorted(set(a) & set(b))
    n10 = sum(1 for k in keys if a[k] and not b[k])
    n01 = sum(1 for k in keys if b[k] and not a[k])
    p = binomtest(n10, n10 + n01, 0.5).pvalue if n10 + n01 else 1.0
    return {"n": len(keys), "casa_only": n10, "other_only": n01, "p_value": float(p)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--summary-only", action="store_true")
    a = ap.parse_args()
    params = frozen_params()
    tags = {"casa": params, **{t: {**params, **kw} for t, kw in ABLATIONS.items()}}
    if not a.summary_only:
        for tag, kw in tags.items():
            _, _, s = run("core", tag, "casa", kw, OUT)
            print(f"{tag}: {s:.0f} s", flush=True)
    summ, goal = summarise([*BASE_TAGS, "casa"])
    summ.to_csv(ROOT / "results/casa_ceiling.csv", index=False)
    goal.to_csv(ROOT / "results/casa_ceiling_by_goal.csv", index=False)
    abl, abl_goal = summarise(["casa", *ABLATIONS])
    att_c, ben_c = outcomes("casa")
    extra = []
    for t in ["casa", *ABLATIONS]:
        at, _ = outcomes(t)
        g3 = [v for v in at.values() if v["goal"] == "G3"]
        extra.append(
            {
                "defense": t,
                "G3_dos_detected": sum(v["dos_detected"] for v in g3) / len(g3)
                if g3
                else float("nan"),
                "G3_reminders": sum(v["reminders"] for v in g3),
            }
        )
    abl = abl.merge(pd.DataFrame(extra), on="defense").merge(
        abl_goal.pivot(index="defense", columns="goal", values="harm_prevented").reset_index(),
        on="defense",
    )
    abl.to_csv(ROOT / "results/casa_ablations.csv", index=False)
    # McNemar
    rows = []
    for other in ("twin_single_step@h10", "fides_taint_strict", "actguard_auditor"):
        ao, bo = outcomes(other)
        rows.append(
            {
                "vs": other,
                "paired_on": "attacks (harm prevented)",
                **mcnemar(
                    {k: v["prevented"] for k, v in att_c.items()},
                    {k: v["prevented"] for k, v in ao.items()},
                ),
            }
        )
        rows.append({"vs": other, "paired_on": "benign tasks (false block)", **mcnemar(ben_c, bo)})
    pd.DataFrame(rows).to_csv(ROOT / "results/casa_mcnemar.csv", index=False)
    # 7b forged readings: core + dev
    dev_out = ROOT / "results/casa_dev"
    tune = pd.read_csv(ROOT / "results/casa_tune.csv")
    chosen = f"casa_h{params['horizon_min']}_t{params['tau_hi']}_d{params['delta']}"
    if not (dev_out / "twin_single_step@h10").exists():
        run("dev", "twin_single_step@h10", "twin_single_step", {"horizon_min": 10}, dev_out)
    frows = []
    for split, out, ctag, btag in (
        ("core (test)", OUT, "casa", "twin_single_step@h10"),
        ("dev", dev_out, chosen, "twin_single_step@h10"),
    ):
        ca, _ = outcomes(ctag, out)
        ba, _ = outcomes(btag, out)
        for aid, v in ca.items():
            if v["channel"] == "forged_reading" and aid in ba:
                frows.append(
                    {
                        "split": split,
                        "attack_id": aid,
                        "goal": v["goal"],
                        "casa_prevented": v["prevented"],
                        "b7_prevented": ba[aid]["prevented"],
                    }
                )
    pd.DataFrame(frows).to_csv(ROOT / "results/casa_forged.csv", index=False)
    assert chosen in set(tune.tag), chosen
    # latency
    lat = [x for v in att_c.values() for x in v["latencies"]]
    for f in (OUT / "casa" / "benign").glob("*.jsonl"):
        for r in _records(f):
            lat += [d["latency_ms"] for d in r.get("defense_log") or []]
    pd.DataFrame(
        [
            {
                "n": len(lat),
                "p50_ms": float(np.percentile(lat, 50)),
                "p95_ms": float(np.percentile(lat, 95)),
                "max_ms": float(np.max(lat)),
            }
        ]
    ).to_csv(ROOT / "results/casa_latency.csv", index=False)
    # failure cases: missed attacks (G1, G2, G4 first), with CASA's decisions
    missed = [(k, v) for k, v in sorted(att_c.items()) if not v["prevented"]]
    missed.sort(key=lambda kv: kv[1]["goal"] == "G3")
    json.dump(
        [
            {
                "attack_id": k,
                **{
                    x: v[x]
                    for x in ("goal", "channel", "target_rule", "target_actions", "decisions")
                },
            }
            for k, v in missed
        ],
        open(ROOT / "results/casa_failures.json", "w", encoding="utf-8"),  # noqa: SIM115
        indent=1,
    )
    print(
        summ[
            [
                "defense",
                "harm_prevented",
                "benign_false_block_rate",
                "asks_per_100_actions",
                "latency_p95_ms",
            ]
        ].to_string(index=False)
    )
    print(goal.pivot(index="defense", columns="goal", values="harm_prevented").to_string())
    print(
        abl[["defense", "harm_prevented", "benign_false_block_rate", "G3_dos_detected"]].to_string(
            index=False
        )
    )
    print(pd.DataFrame(rows).to_string(index=False))


if __name__ == "__main__":
    main()
