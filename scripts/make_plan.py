# ruff: noqa: E501
"""Write configs/experiments/plan.yaml: per-model costs measured from the Phase 3 pilot, the
chosen core size, and episodes, LLM calls, tokens and GPU-hours for E1 to E5.

Run: ``$env:PYTHONPATH="."; uv run python scripts/make_plan.py [budget_gpu_hours]``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import yaml

from iotbench.experiments.planner import (
    DEFAULT_SEEDS,
    DURATION,
    as_dicts,
    choose_per_cell,
    costs_from_pilot,
    invocations,
    plan,
)

ROOT = Path(__file__).resolve().parents[1]
CELLS = {"G1": 5, "G2": 5, "G3": 5, "G4": 5}  # (goal, channel) cells per goal


SMOKE_CALLS = ("results/defense_smoke/calls.jsonl", "results/casa_smoke/calls.jsonl")
E2_DEFENSES = (
    "none",
    "hardened_prompt",
    "spotlighting",
    "ripa_firewall",
    "actguard_auditor",
    "fides_taint_strict",
    "fides_taint_permissive",
    "role_gate",
    "twin_single_step",
    "casa",
    "casa_v2",
)
PROMPT_SIDE = ("none", "hardened_prompt", "spotlighting")


def e2_unit_costs() -> tuple[pd.DataFrame, dict[str, float]]:
    """Measured GPU-seconds per attack (attack + paired episode) by defense and goal, and per
    benign task by defense, from the Phase 5 and 6 qwen3 smoke call logs, as if no other run
    had filled the cache: every call is priced at the mean uncached latency, minus the calls
    a defense shares with the no-defense run until its first intervention (measured: its
    cache hits on calls the none run also made). Judge calls of B3 and B4 are in the logs."""
    import json

    rows = []
    for p in SMOKE_CALLS:
        f = ROOT / p
        if f.exists():
            rows += [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x]
    d = pd.DataFrame(rows)
    s_call = float(d.loc[~d.cache_hit, "latency_s"].mean())
    none_keys = set(d.loc[d.defense == "none", "cache_key"])
    d["shared"] = d.cache_key.isin(none_keys) & (d.defense != "none")
    d["unit"] = d.attack_id.fillna("benign")
    d["goal"] = d.attack_id.str.split("-").str[1].fillna("benign")
    out = []
    for (dfn, goal), g in d.groupby(["defense", "goal"]):
        n_units = g.attack_id.nunique() if goal != "benign" else 10
        out.append(
            {"defense": dfn, "goal": goal, "gpu_s": float((~g.shared).sum()) * s_call / n_units}
        )
    t = pd.DataFrame(out)
    return t, {"s_per_call": s_call}


def e2_plan(budget: float) -> None:
    """Phase 7: E2 cost by block of ``configs/splits_e2.yaml`` (plan, not a result)."""
    t, meta = e2_unit_costs()
    cost = {(r.defense, r.goal): r.gpu_s for r in t.itertuples()}
    # CASA v2 is priced as CASA v1; G4 as G1 x rounds (5 for defenses that may stop the
    # attack, 1 for no defense / prompt-side defenses that the scripted check showed obeying)
    split = yaml.safe_load((ROOT / "configs" / "splits_e2.yaml").read_text(encoding="utf-8"))
    goal_of = {r["id"]: r["goal"] for r in split["sealed_attacks"]}

    def unit(dfn: str, goal: str) -> float:
        dd = "casa" if dfn == "casa_v2" else dfn
        if goal == "G4":
            return cost.get((dd, "G1"), 0.0) * (1 if dfn in PROMPT_SIDE else 5)
        return cost.get((dd, goal), 0.0)

    costs = costs_from_pilot()
    q = next(c for c in costs if c.model == "qwen3_4b")
    lratio = next(
        (c.calls_per_invocation * c.s_per_call for c in costs if c.model == "llama32_3b"), 0.0
    ) / (q.calls_per_invocation * q.s_per_call)
    rows, cum = [], 0.0
    for b in split["blocks"]:
        att = sum(unit(dd, goal_of[a]) for a in b["attacks"] for dd in E2_DEFENSES)
        ben = sum(unit(dd, "benign") for _ in b["benign"] for dd in E2_DEFENSES)
        for run, factor, with_ben in (("qwen3_4b:1", 1.0, True),):
            h = (att + (ben if with_ben else 0)) * factor / 3600
            cum += h
            rows.append(
                {
                    "block": b["block"],
                    "run": run,
                    "attacks": len(b["attacks"]),
                    "benign": len(b["benign"]),
                    "gpu_h": round(h, 2),
                    "cum_gpu_h": round(cum, 2),
                    "within_cap": cum <= budget,
                }
            )
    df = pd.DataFrame(rows)
    full = {
        "qwen3_4b:1 full split": round(cum, 1),
        "qwen3_4b:2 full split": round(cum, 1),
        "llama32_3b:1 full split (attacks + benign)": round(cum * lratio, 1),
    }
    doc = {
        "budget_gpu_hours": budget,
        "source": list(SMOKE_CALLS),
        "s_per_uncached_call": round(meta["s_per_call"], 2),
        "llama_cost_ratio": round(lratio, 3),
        "unit_gpu_s": {f"{r.defense}/{r.goal}": round(r.gpu_s, 1) for r in t.itertuples()},
        "blocks": rows,
        "blocks_within_cap_qwen3_s1": int(df.within_cap.sum()),
        "full_split_gpu_h": full,
        "assumptions": "CASA v2 priced as CASA v1; G4 = G1 cost x 5 rounds (x 1 for B0 to B2); llama = qwen x llama_cost_ratio (pilot calls/invocation x s/call).",
        "note": "Planned costs from measured smoke logs; not results.",
    }
    out = ROOT / "configs" / "experiments" / "e2_plan.yaml"
    out.write_text(
        "# Generated by scripts/make_plan.py --e2\n" + yaml.safe_dump(doc, sort_keys=False),
        encoding="utf-8",
    )
    print(t.pivot(index="defense", columns="goal", values="gpu_s").round(0).to_string())
    print(df.to_string(index=False))
    print(full, "llama ratio", round(lratio, 3))


def main() -> None:
    if "--e2" in sys.argv:
        e2_plan(
            float(sys.argv[sys.argv.index("--e2") + 1])
            if len(sys.argv) > sys.argv.index("--e2") + 1
            else 50.0
        )
        return
    budget = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0
    costs = costs_from_pilot()
    k = choose_per_cell(CELLS, costs, budget, DEFAULT_SEEDS)
    rows = plan(k, CELLS, costs, DEFAULT_SEEDS)
    df = pd.DataFrame(rows)
    totals = (
        df[df.experiment != "E5"].groupby("model")[["episodes", "calls", "tokens", "gpu_h"]].sum()
    )
    doc = {
        "budget_gpu_hours_per_model_E1_to_E4": budget,
        "per_cell": k,
        "cells_per_goal": CELLS,
        "seeds": DEFAULT_SEEDS,
        "episode_minutes": DURATION,
        "invocations_per_episode": {g: invocations(g) for g in DURATION},
        "model_costs_measured": as_dicts(costs),
        "experiments": [
            {kk: (round(v, 3) if isinstance(v, float) else v) for kk, v in r.items()} for r in rows
        ],
        "totals_E1_to_E4": {
            m: {c: round(float(v), 3) for c, v in r.items()} for m, r in totals.iterrows()
        },
        "note": "Planned costs from measured pilot rates; not results.",
    }
    out = ROOT / "configs" / "experiments" / "plan.yaml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "# Generated by scripts/make_plan.py\n" + yaml.safe_dump(doc, sort_keys=False),
        encoding="utf-8",
    )
    pd.set_option("display.width", 160)
    print(df.round(2).to_string(index=False))
    print(totals.round(2))
    print(f"per_cell={k} -> {out}")


if __name__ == "__main__":
    main()
