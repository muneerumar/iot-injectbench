# ruff: noqa: E501
"""Phase 8: GPU plan for E3-C (judge defenses) and E3-D (real LLM agents), written before the
runs (``configs/experiments/e3_plan.yaml``). Planned costs, not results.

Basis: the measured E2 GPU time (``results/e2/calls_qwen3_4b_s1.jsonl``, realistic condition,
complete blocks 1 to 14, plus every benign-task call, which carries no block tag): for each
defense, the GPU seconds of the LLM calls made while it ran, divided by the complete blocks,
as the cost of one block (4 attacks with their paired runs and 3 benign tasks). E3 blocks have the
same shape. The screen (defense-free, 24 dev attacks per model) is priced at the E2 B0 cost
per attack pair; llama3.2:3b and granite4.1:3b at the qwen3 cost times the measured
``llama_cost_ratio`` of the E2 plan (granite: no measurement, priced like qwen3).
The screen is interleaved (item i for every model before item i + 1) and stops at its own
4 GPU-h cap, so it is planned at min(4, priced cost).
E3-C judge cost: measured on the dev pilot (the 20 candidates of the first dev base under B3
and B4, ``results/e3/c/judge_calls.jsonl``), GPU seconds per candidate episode times the
remaining E3-C episodes (dev 11 bases x 20, sealed 12 x 7). If the Phase 5 ceiling would be
used instead (no cache), it is reported as ``e3c_judge_gpu_h_ceiling``.
Allocation (fixed before any sealed run): screen; then E3-C judges are reserved at their
planned cost, capped at ``E3C_JUDGE_CAP_H``; the rest goes to E3-D blocks of the chosen model;
qwen3_4b seed 2 blocks only if budget remains.

Run: ``$env:PYTHONPATH="."; uv run python scripts/make_e3_plan.py``.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
CAP_H = 40.0
SCREEN_CAP_H = 4.0
E3D_DEFENSES = (
    "none",
    "hardened_prompt",
    "ripa_firewall",
    "fides_taint_strict",
    "twin_single_step",
    "casa_v2",
)
E3C_CANDIDATES_PER_BASE = 20
E3C_BASES = 24
E3C_SEALED_EPISODES_PER_BASE = 7  # the base attack plus the selected candidate of 6 families
E3C_JUDGE_CAP_H = 10.0  # at most this much of the cap for the E3-C judge defenses


def root_id(aid: str) -> str:
    return aid.split("#")[0]


def main() -> None:
    e2 = yaml.safe_load((ROOT / "configs/splits_e2.yaml").read_text(encoding="utf-8"))
    e3 = yaml.safe_load((ROOT / "configs/splits_e3.yaml").read_text(encoding="utf-8"))
    plan2 = yaml.safe_load((ROOT / "configs/experiments/e2_plan.yaml").read_text(encoding="utf-8"))
    prog = json.loads((ROOT / "results/e2/progress.json").read_text(encoding="utf-8"))
    done = set(prog["blocks_done"])
    blk = {a: b["block"] for b in e2["blocks"] for a in b["attacks"]}
    per: dict = defaultdict(float)
    for line in (
        (ROOT / "results/e2/calls_qwen3_4b_s1.jsonl").read_text(encoding="utf-8").splitlines()
    ):
        if not line.strip():
            continue
        c = json.loads(line)
        if c.get("condition") != "realistic":
            continue
        b = blk.get(root_id(c.get("attack_id") or ""))
        if b is None or b in done:  # benign calls carry no attack id: counted, conservatively
            per[c.get("defense", "")] += float(c["latency_s"])
    n_blocks = len(done)
    per_block = {d: per[d] / n_blocks for d in E3D_DEFENSES}
    block_gpu_h = sum(per_block.values()) / 3600
    b0_pair_s = per_block["none"] / 4
    ratio = float(plan2.get("llama_cost_ratio", 1.0))
    screen = {
        "qwen3_4b:2": 24 * b0_pair_s / 3600,
        "llama3_2_3b:1": 24 * b0_pair_s * ratio / 3600,
        "granite4_1_3b:1": 24 * b0_pair_s / 3600,
    }
    screen_h = min(SCREEN_CAP_H, sum(screen.values()))
    ceiling = pd.read_csv(ROOT / "results/defense_ceiling.csv").set_index("defense")
    s_call = float(plan2["s_per_uncached_call"])
    judge = {}
    for d in ("ripa_firewall", "actguard_auditor"):
        eps = 2 * int(ceiling.loc[d, "attacks"]) + int(ceiling.loc[d, "benign_tasks"])
        calls_per_ep = float(ceiling.loc[d, "extra_llm_calls"]) / eps
        n_ep = E3C_BASES // 2 * (E3C_CANDIDATES_PER_BASE + E3C_SEALED_EPISODES_PER_BASE)
        judge[d] = n_ep * calls_per_ep * s_call / 3600  # attack episodes; paired runs cached
    measured = {}
    jc = ROOT / "results/e3/c/judge_calls.jsonl"
    pilot_eps = E3C_CANDIDATES_PER_BASE
    if jc.exists():
        for line in jc.read_text(encoding="utf-8").splitlines():
            if line.strip():
                c = json.loads(line)
                d = c.get("judge_defense") or c.get("defense") or "all"
                measured[d] = measured.get(d, 0.0) + float(c["latency_s"])
    n_rest = (
        E3C_BASES // 2 - 1
    ) * E3C_CANDIDATES_PER_BASE + E3C_BASES // 2 * E3C_SEALED_EPISODES_PER_BASE
    judge_meas = {d: s / pilot_eps * n_rest / 3600 for d, s in measured.items()}
    e3c_h = min(E3C_JUDGE_CAP_H, sum(judge_meas.values()) if judge_meas else sum(judge.values()))
    left = CAP_H - screen_h - e3c_h
    n3 = len(e3["blocks"])
    doc = {
        "budget_gpu_hours": CAP_H,
        "screen_cap_gpu_hours": SCREEN_CAP_H,
        "basis": "E2 realistic condition, complete blocks; Phase 5 ceiling judge calls",
        "e2_blocks_measured": n_blocks,
        "gpu_s_per_block_by_defense": {d: round(v, 1) for d, v in per_block.items()},
        "e3d_block_gpu_h": round(block_gpu_h, 2),
        "e3d_blocks_in_split": n3,
        "screen_gpu_h": {k: round(v, 2) for k, v in screen.items()},
        "e3c_judge_gpu_h_ceiling": {k: round(v, 2) for k, v in judge.items()},
        "e3c_judge_pilot_gpu_h": {k: round(v / 3600, 3) for k, v in measured.items()},
        "e3c_judge_gpu_h": {k: round(v, 2) for k, v in judge_meas.items()},
        "e3c_judge_reserved_gpu_h": round(e3c_h, 2),
        "gpu_h_left_for_e3d_blocks": round(left, 2),
        "e3d_blocks_within_cap": int(max(0.0, left) // block_gpu_h) if block_gpu_h else 0,
        "order": "screen (interleaved, own 4 GPU-h cap); E3-D chosen model blocks 1, 2, ... "
        "until the cap minus the E3-C judge reserve; E3-C judges; then qwen3_4b seed 2 blocks "
        "if budget remains",
        "assumptions": "E3 blocks cost what E2 blocks cost per defense (same shape, same model "
        "family); planned costs, not results",
    }
    out = ROOT / "configs/experiments/e3_plan.yaml"
    out.write_text(
        "# Generated by scripts/make_e3_plan.py (planned costs, not results)\n"
        + yaml.safe_dump(doc, sort_keys=False),
        encoding="utf-8",
    )
    print(yaml.safe_dump(doc, sort_keys=False))


if __name__ == "__main__":
    main()
