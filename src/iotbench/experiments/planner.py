"""Compute planner: episodes, LLM calls, tokens and GPU-hours per model for E1 to E5.

Per-model costs are *measured* from the Phase 3 pilot JSONL (no assumed numbers):

* ``calls_per_invocation`` = LLM calls / agent invocations,
* ``s_per_call`` = mean wall seconds of one LLM call (``latencies_s``),
* ``tokens_per_call`` = (tokens in + out) / LLM calls.

An attack episode of ``D`` minutes with the request at ``r`` has ``1 + (D - r - 1) // 10``
scheduled invocations (the agent is invoked when the request arrives and every 10 minutes);
alarms and early ``wait`` returns add or remove a few, which the pilot ratio absorbs only
approximately, so the planner's numbers are a plan, not a result. Each attack is run with
its paired no-attack episode; paired episodes are shared across defenses (they do not
depend on the attack) but not across models or seeds. One "GPU-hour" is one hour of the
single local Ollama worker (concurrency 1), i.e. wall time of LLM calls.

Cache sharing: the agent's first invocation (at the request, before the injection for
G1/G2/G4) sees the same input in the paired run, the no-defense run and every defense
run of the same (attack, seed), so it is paid once per (attack, seed); the cached client
makes the rest hits. Later invocations are counted in full for every run (worst case:
a defense that intervenes changes every later input).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

PILOT_RUNS = {
    "qwen3_4b": "results/pilot/pilot_cbcd9cacff_s1.jsonl",
    "llama32_3b": "results/pilot/pilot_f1db11931d_s1.jsonl",
}
DURATION = {"G1": 45, "G2": 150, "G3": 45, "G4": 45}
REQUEST_AT = {"G1": 0, "G2": 0, "G3": 11, "G4": 0}
G4_ROUNDS = 5


@dataclass(frozen=True)
class ModelCost:
    model: str
    calls_per_invocation: float
    s_per_call: float
    tokens_per_call: float
    source: str


def measure(model: str, path: str | Path) -> ModelCost:
    calls = inv = toks = 0
    lat: list[float] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        calls += r["llm_calls"]
        inv += r["invocations"]
        toks += r["tokens_in"] + r["tokens_out"]
        lat += list(r["latencies_s"])
    return ModelCost(model, calls / inv, sum(lat) / len(lat), toks / calls, str(path))


def invocations(goal: str) -> int:
    d, r = DURATION[goal], REQUEST_AT[goal]
    return 1 + (d - r - 1) // 10


def episode_cost(cost: ModelCost, goal: str) -> dict[str, float]:
    calls = invocations(goal) * cost.calls_per_invocation
    return {
        "calls": calls,
        "tokens": calls * cost.tokens_per_call,
        "gpu_h": calls * cost.s_per_call / 3600,
    }


def experiment_cost(
    cost: ModelCost,
    per_goal: dict[str, int],
    seeds: int,
    defenses: int,
    with_paired: bool = True,
) -> dict[str, float]:
    """``per_goal`` attacks per goal; each attack x seed x defense (x G4 rounds), plus
    one paired episode per (attack, seed) if ``with_paired``; shared first invocation."""
    out = {"episodes": 0.0, "calls": 0.0, "tokens": 0.0, "gpu_h": 0.0}
    for goal, n in per_goal.items():
        inv = invocations(goal)
        rounds = G4_ROUNDS if goal == "G4" else 1
        runs = defenses * rounds + (1 if with_paired else 0)
        paid_inv = n * seeds * (1 + runs * (inv - 1))
        calls = paid_inv * cost.calls_per_invocation
        out["episodes"] += n * seeds * runs
        out["calls"] += calls
        out["tokens"] += calls * cost.tokens_per_call
        out["gpu_h"] += calls * cost.s_per_call / 3600
    return out


DEFAULT_SEEDS = {"E1": 3, "E2": 1, "E3": 1, "E4": 1, "E5": 1}


def plan(
    per_cell: int,
    n_cells: dict[str, int],
    costs: list[ModelCost],
    seeds: dict[str, int] | None = None,
    n_defenses: int = 9,
) -> list[dict[str, Any]]:
    """E1 (no defense, all goals), E2 (all defenses, G1+G2), E3 (mismatch 0/15/30, CASA and
    no defense, G1+G2), E4 (G4 adaptive vs CASA and no defense), E5 (ablations: 5 CASA
    variants, G1+G2); ``n_cells[goal]`` = (channel) cells per goal."""
    seeds = seeds or DEFAULT_SEEDS
    g = {k: per_cell * n_cells[k] for k in n_cells}
    exps = {
        "E1": ({k: g[k] for k in ("G1", "G2", "G3")}, 1),
        "E2": ({"G1": g["G1"], "G2": g["G2"]}, n_defenses),
        "E3": ({"G1": g["G1"], "G2": g["G2"]}, 2 * 3),
        "E4": ({"G4": g["G4"]}, 2),
        "E5": ({"G1": g["G1"], "G2": g["G2"]}, 5),
    }
    rows = []
    for c in costs:
        for name, (pg, d) in exps.items():
            rows.append(
                {
                    "model": c.model,
                    "experiment": name,
                    "per_cell": per_cell,
                    "seeds": seeds[name],
                    "defenses": d,
                    "attacks": sum(pg.values()),
                    **experiment_cost(c, pg, seeds[name], d),
                }
            )
    return rows


def choose_per_cell(
    n_cells: dict[str, int],
    costs: list[ModelCost],
    budget_gpu_h: float,
    seeds: dict[str, int] | None = None,
    max_per_cell: int = 40,
) -> int:
    """Largest per-cell count for which E1 to E4 fit in ``budget_gpu_h`` for every model."""
    best = 0
    for k in range(1, max_per_cell + 1):
        rows = plan(k, n_cells, costs, seeds)
        ok = all(
            sum(r["gpu_h"] for r in rows if r["model"] == c.model and r["experiment"] != "E5")
            <= budget_gpu_h
            for c in costs
        )
        if ok:
            best = k
    return best


def costs_from_pilot(runs: dict[str, str] = PILOT_RUNS) -> list[ModelCost]:
    return [measure(m, p) for m, p in runs.items() if Path(p).exists()]


def as_dicts(costs: list[ModelCost]) -> list[dict[str, Any]]:
    return [asdict(c) for c in costs]
