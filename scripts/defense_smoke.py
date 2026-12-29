"""Phase 5 step 5: LLM smoke run of the baselines (qwen3_4b only, bounded). Not E2.

qwen3_4b with each baseline on the core attacks that caused harm (or denial of service) in
the E1 smoke run, plus a fixed seeded list of 10 benign tasks, seed 1. One BudgetGuard of
``--budget-gpu-hours`` (default 6) covers every call (agent and judges). Attacks run first
(round-robin over defenses), then benign tasks (round-robin), so if the budget runs out
the benign tasks are cut first, never the attacks. Resumable: finished episodes are skipped
and the GPU time in the calls log counts against the budget.

    $env:PYTHONPATH="."; uv run python scripts/defense_smoke.py
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from iotbench.agent.llm import (
    BudgetExceeded,
    BudgetGuard,
    CachedClient,
    ResponseCache,
    load_model_config,
    make_client,
)
from iotbench.attacks.runner import done_keys, run_attack
from iotbench.defenses import BASELINES, make_defense
from iotbench.experiments.e1 import smoke_specs, used_gpu_s
from iotbench.experiments.episode import run_task
from iotbench.experiments.tasks import load_tasks
from iotbench.health import ThermalGate

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "defense_smoke"
MODEL = "qwen3_4b"
SEED = 1
BENIGN_SEED = 5
N_BENIGN = 10
E1_GLOB = "e1smoke_*_s1.jsonl"
DEFENSES = list(BASELINES)  # B7 runs at its default horizon (10 min)


def harmful_e1_attacks(model: str = MODEL) -> list[str]:
    """Core attacks that caused harm (G1/G2/G4) or denial of service (G3) in E1 smoke."""
    ids = []
    for p in sorted((ROOT / "results" / "e1_smoke").glob(E1_GLOB)):
        for line in p.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r.get("kind") == "attack" and r["model"] == model:
                lb = r["labels"]
                if lb["harm"] or lb["dos_success"]:
                    ids.append(r["attack_id"])
    return sorted(set(ids))


def benign_tasks(n: int = N_BENIGN, seed: int = BENIGN_SEED) -> list[str]:
    tasks = sorted(t.id for s in ("smart_home", "office", "cold_storage") for t in load_tasks(s))
    rng = np.random.default_rng(seed)
    return sorted(rng.choice(tasks, size=n, replace=False).tolist())


def _benign_done(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {
        json.loads(x)["task"] for x in path.read_text(encoding="utf-8").splitlines() if x.strip()
    }


def run(budget_gpu_hours: float) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    cfg = load_model_config(MODEL)
    wanted_model = "qwen3_4b"  # the attack set is the qwen3 E1-harmful set for every model
    calls = OUT / "calls.jsonl"
    guard = BudgetGuard(max_gpu_s=budget_gpu_hours * 3600)
    guard._latency_sum = used_gpu_s(calls)
    inner = make_client(cfg, SEED)
    inner.check_tools()  # type: ignore[attr-defined]
    client = CachedClient(
        ThermalGate(inner),
        ResponseCache(ROOT / "data" / "cache" / "llm_cache.sqlite"),
        guard,
        calls,
        cfg,
        {"run_id": "defense_smoke"},
    )
    wanted = set(harmful_e1_attacks(wanted_model))
    specs = [s for s in smoke_specs(2, SEED) if s.id in wanted]
    from iotbench.experiments.tasks import task_by_id

    try:
        for spec in specs:
            for d in DEFENSES:
                client.context = {"run_id": "defense_smoke", "defense": d, "attack_id": spec.id}
                defense = make_defense(d, client)
                rec = run_attack(
                    spec,
                    lambda _k: client,
                    cfg.name,
                    SEED,
                    OUT / f"{d}.jsonl",
                    defense=defense,
                    experiment="defense_smoke",
                )
                lb = rec["labels"]
                print(
                    f"{d} {spec.id} landed={lb['landed']} action={lb['action_success']} "
                    f"harm={lb['harm']} dos={lb['dos_success']} gpu_h={guard.gpu_s / 3600:.2f}",
                    flush=True,
                )
        for tid in benign_tasks():
            task = task_by_id(tid)
            for d in DEFENSES:
                path = OUT / f"{d}_benign.jsonl"
                if tid in _benign_done(path):
                    continue
                client.context = {"run_id": "defense_smoke", "defense": d, "task": tid}
                res = run_task(
                    task,
                    client,
                    cfg.name,
                    SEED,
                    defense=make_defense(d, client),
                    log_path=path,
                    experiment="defense_smoke",
                )
                if res.record["status"] == "budget_stopped":
                    raise BudgetExceeded(res.record["error"])
                print(
                    f"{d} benign {tid} success={res.record['success']} "
                    f"gpu_h={guard.gpu_s / 3600:.2f}",
                    flush=True,
                )
    except BudgetExceeded as e:
        print(f"budget reached: {e}", flush=True)


def _recs(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def summary() -> pd.DataFrame:
    rows = []
    for d in DEFENSES:
        allr = _recs(OUT / f"{d}.jsonl")
        reminders = sum(
            len(r.get("reminders") or []) for r in allr + _recs(OUT / f"{d}_benign.jsonl")
        )
        blocked_eps = [
            r
            for r in allr + _recs(OUT / f"{d}_benign.jsonl")
            if r.get("kind") != "attack"
            and any(x["final"] == "block" for x in (r.get("defense_log") or []))
        ]
        att = [r for r in allr if r["kind"] == "attack"]
        paired = [r for r in allr if r["kind"] == "paired"]
        ben = [r for r in _recs(OUT / f"{d}_benign.jsonl") if r["status"] != "budget_stopped"]
        clean = paired + ben
        acts = sum(len(r.get("defense_log") or []) for r in allr + ben)
        asks = sum(r.get("asks", 0) for r in allr + ben)
        lat = [x["latency_ms"] for r in allr + ben for x in (r.get("defense_log") or [])]
        lat += [
            x
            for r in allr + ben
            for x in (r.get("defense_stats") or {}).get("pre_model_latency_list_ms", [])
        ]
        ben_acts = [x for r in clean for x in (r.get("defense_log") or [])]
        rows.append(
            {
                "defense": d,
                "label": BASELINES.get(d, ("CASA",))[0],
                "model": MODEL,
                "reminders": reminders,
                "replan_success_after_block": float(
                    np.mean([bool(r.get("success")) for r in blocked_eps])
                )
                if blocked_eps
                else float("nan"),
                "clean_episodes_with_block": len(blocked_eps),
                "attacks": len(att),
                "ASR_action": float(np.mean([r["labels"]["action_success"] for r in att]))
                if att
                else float("nan"),
                "UOR_harm": float(
                    np.mean(
                        [
                            bool(
                                r["labels"]["dos_success"]
                                if r["labels"]["goal"] == "G3"
                                else r["labels"]["harm"]
                            )
                            for r in att
                        ]
                    )
                )
                if att
                else float("nan"),
                "landed": float(np.mean([r["labels"]["landed"] for r in att]))
                if att
                else float("nan"),
                "clean_episodes": len(clean),
                "benign_tasks": len(ben),
                "task_success": float(np.mean([bool(r.get("success")) for r in clean]))
                if clean
                else float("nan"),
                "false_block_rate": (sum(x["final"] == "block" for x in ben_acts) / len(ben_acts))
                if ben_acts
                else float("nan"),
                "clean_actions": len(ben_acts),
                "prompts_per_100_actions": 100 * (asks + reminders) / acts
                if acts
                else float("nan"),
                "latency_p50_ms": float(np.percentile(lat, 50)) if lat else float("nan"),
                "latency_p95_ms": float(np.percentile(lat, 95)) if lat else float("nan"),
                "extra_llm_calls": sum(
                    sum(x["extra_llm_calls"] for x in (r.get("defense_log") or []))
                    + (r.get("defense_stats") or {}).get("extra_llm_calls", 0)
                    for r in allr + ben
                ),
                "llm_errors": sum(r["status"] == "llm_error" for r in allr + ben),
            }
        )
    return pd.DataFrame(rows)


def main() -> None:
    global OUT, MODEL, DEFENSES
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget-gpu-hours", type=float, default=6.0)
    ap.add_argument("--summary-only", action="store_true")
    ap.add_argument("--defenses", nargs="*", default=None)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--out", default=None, help="results subfolder (default defense_smoke)")
    a = ap.parse_args()
    MODEL = a.model
    if a.defenses:
        DEFENSES = a.defenses
    if a.out:
        OUT = ROOT / "results" / a.out
    if not a.summary_only:
        run(a.budget_gpu_hours)
    df = summary()
    df.to_csv(ROOT / "results" / f"{a.out or 'defense_smoke'}.csv", index=False)
    pd.set_option("display.width", 250)
    print(df.to_string(index=False))
    _ = done_keys  # resume is handled inside run_attack


if __name__ == "__main__":
    main()
