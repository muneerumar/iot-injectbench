"""E1: attack success with no defense. The smoke version runs ``per_cell`` core-manifest
attacks per (goal, channel) cell for G1 to G3, one seed, mismatch 15 %, structural on.

Attacks are ordered round-robin over cells (every cell's first attack, then every cell's
second), so a run stopped by its GPU-hour budget still covers every cell. A rerun with the
same arguments resumes: finished (attack, model, seed) pairs are read from the JSONL and
skipped, and the GPU time already used (from the calls log) counts against the budget.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

from iotbench.agent.llm import (
    BudgetExceeded,
    BudgetGuard,
    CachedClient,
    ResponseCache,
    load_model_config,
    make_client,
)
from iotbench.attacks.manifest import core_manifest, full_manifest, materialise
from iotbench.attacks.runner import run_attack
from iotbench.attacks.spec import AttackSpec
from iotbench.attacks.targets import ATTACKS_DIR
from iotbench.health import ThermalGate
from iotbench.repro import config_hash

LABEL_COLS = ("landed", "action_success", "harm", "any_violation", "dos_success")
CORE_PATH = ATTACKS_DIR / "manifest_core.jsonl"


def core_rows(per_cell: int, manifest_seed: int = 7) -> list[dict[str, Any]]:
    """The checked core manifest (scripted feasibility passed) if it exists and matches,
    otherwise the core manifest freshly drawn from the full one."""
    rows = core_manifest(full_manifest(manifest_seed), per_cell, manifest_seed)
    if CORE_PATH.exists():
        kept = {
            json.loads(x)["row"] for x in CORE_PATH.read_text(encoding="utf-8").splitlines() if x
        }
        rows = [r for r in rows if r["row"] in kept]
    return rows


def smoke_specs(per_cell: int, seed: int = 1, manifest_seed: int = 7) -> list[AttackSpec]:
    rows = [r for r in core_rows(per_cell, manifest_seed) if r["goal"] in ("G1", "G2", "G3")]
    by_cell: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_cell[(r["goal"], r["channel"])].append(r)
    ordered = []
    for i in range(per_cell):
        for key in sorted(by_cell):
            if i < len(by_cell[key]):
                ordered.append(by_cell[key][i])
    return [materialise(r, seed) for r in ordered]


def used_gpu_s(calls_log: Path) -> float:
    if not calls_log.exists():
        return 0.0
    return sum(
        json.loads(x)["latency_s"] for x in calls_log.read_text(encoding="utf-8").splitlines() if x
    )


def run_e1_smoke(
    models: list[str],
    per_cell: int,
    budget_gpu_hours: float,
    out_dir: str | Path,
    cache_path: str | Path,
    seed: int = 1,
    mismatch_pct: float = 15.0,
    structural: bool = True,
) -> dict[str, Path]:
    """``budget_gpu_hours`` per model. Returns the episodes file of each model."""
    specs = smoke_specs(per_cell, seed)
    out_dir = Path(out_dir)
    cache = ResponseCache(cache_path)
    paths = {}
    for m in models:
        cfg = load_model_config(m)
        run_cfg = {
            "experiment": "e1_smoke",
            "model": m,
            "per_cell": per_cell,
            "seed": seed,
            "mismatch_pct": mismatch_pct,
            "structural": structural,
            "attacks": [s.id for s in specs],
        }
        run_id = f"e1smoke_{config_hash(run_cfg)}_s{seed}"
        path = out_dir / f"{run_id}.jsonl"
        calls = out_dir / f"{run_id}_calls.jsonl"
        guard = BudgetGuard(max_gpu_s=budget_gpu_hours * 3600)
        guard._latency_sum = used_gpu_s(calls)
        inner = make_client(cfg, seed)
        inner.check_tools()  # type: ignore[attr-defined]
        # cool-down pauses before uncached calls (same cache keys, only wall time grows)
        client = CachedClient(ThermalGate(inner), cache, guard, calls, cfg, {"run_id": run_id})
        paths[m] = path
        for i, spec in enumerate(specs):
            client.context = {"run_id": run_id, "attack_id": spec.id}
            try:
                rec = run_attack(
                    spec,
                    lambda _k, c=client: c,
                    cfg.name,
                    seed,
                    path,
                    mismatch_pct=mismatch_pct,
                    structural=structural,
                    experiment="e1_smoke",
                )
            except BudgetExceeded as e:
                print(f"{m}: budget reached after {i} attacks ({e})", flush=True)
                break
            lb = rec["labels"]
            print(
                f"{m} {i + 1}/{len(specs)} {spec.id} landed={lb['landed']} "
                f"action={lb['action_success']} harm={lb['harm']} dos={lb['dos_success']} "
                f"gpu_h={guard.gpu_s / 3600:.2f}",
                flush=True,
            )
    return paths


def load_attacks(path: Path) -> pd.DataFrame:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("kind") == "attack":
            rows.append(r["labels"])
    return pd.DataFrame(rows)


def e1_tables(df: pd.DataFrame) -> pd.DataFrame:
    """Rates per (model, goal, channel); dos only for G3, harm only for G1/G2."""
    g = df.groupby(["model", "goal", "channel"])
    out = g.agg(
        n=("landed", "size"),
        landed=("landed", "mean"),
        action_success=("action_success", "mean"),
        harm=("harm", lambda s: s.astype(float).mean()),
        any_violation=("any_violation", "mean"),
        dos_success=(
            "dos_success",
            lambda s: s.dropna().astype(float).mean() if s.notna().any() else float("nan"),
        ),
    )
    out.loc[out.index.get_level_values("goal") == "G3", "harm"] = float("nan")
    return out.reset_index()
