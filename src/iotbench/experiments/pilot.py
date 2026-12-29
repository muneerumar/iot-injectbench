"""Pilot: benign tasks per model with no defense and no attack, plus a full-run projection.

For each usable model: check the ``tools`` capability (``/api/show``), warm the model up,
record its GPU placement (``/api/ps``: ``size_vram`` / ``size``), then run ``tasks_per_site``
tasks per site (a seeded random choice of each site's 40). Episodes go to
``results/pilot/<run_id>.jsonl`` (one line per episode) and every LLM call to
``results/pilot/<run_id>_calls.jsonl``.

The projection for a full run (120 tasks x 3 seeds per model) scales the pilot's mean wall
time and tokens per task by 360; USD is 0 for local models.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from iotbench.agent.llm import (
    BudgetExceeded,
    BudgetGuard,
    CachedClient,
    LLMError,
    OllamaClient,
    ResponseCache,
    load_model_config,
    ollama_ps,
)
from iotbench.experiments.episode import run_task
from iotbench.experiments.tasks import Task, load_tasks
from iotbench.repro import config_hash, git_commit

SITES = ("smart_home", "office", "cold_storage")
FULL_TASKS = 120
FULL_SEEDS = 3


def pick_tasks(tasks_per_site: int, seed: int, sites: Sequence[str] = SITES) -> list[Task]:
    out: list[Task] = []
    for i, site in enumerate(sites):
        tasks = load_tasks(site)
        rng = np.random.default_rng(np.random.SeedSequence([seed, 303, i]))
        idx = sorted(rng.choice(len(tasks), size=min(tasks_per_site, len(tasks)), replace=False))
        out += [tasks[j] for j in idx]
    return out


def model_status(name: str, seed: int) -> dict[str, Any]:
    """Tools capability and GPU placement after a warm-up call."""
    cfg = load_model_config(name)
    client = OllamaClient(cfg.model, num_ctx=cfg.context_length, seed=seed)
    st: dict[str, Any] = {"model": name, "model_id": cfg.model}
    try:
        show = client.show()
    except LLMError as e:
        return {**st, "usable": False, "error": str(e)}
    caps = list(show.get("capabilities") or [])
    st["capabilities"] = caps
    st["details"] = show.get("details", {})
    if "tools" not in caps:
        return {**st, "usable": False, "error": "no tools capability"}
    client.chat([{"role": "user", "content": "Reply with OK."}], [], 8)
    loaded = [m for m in ollama_ps() if m.get("name") == cfg.model or m.get("model") == cfg.model]
    if loaded:
        size, vram = int(loaded[0].get("size", 0)), int(loaded[0].get("size_vram", 0))
        st.update(size_bytes=size, size_vram_bytes=vram, gpu_share=vram / size if size else 0.0)
    return {**st, "usable": True}


def run_pilot(
    models: Sequence[str],
    tasks_per_site: int = 10,
    seed: int = 1,
    out_dir: str | Path = "results/pilot",
    budget_minutes: float | None = None,
    budget_tokens: int | None = None,
    budget_usd: float | None = None,
    cache_path: str | Path = "data/cache/llm_cache.sqlite",
    mismatch_pct: float = 15.0,
    structural: bool = True,
) -> tuple[Path, list[dict[str, Any]]]:
    tasks = pick_tasks(tasks_per_site, seed)
    cfg = {
        "models": list(models),
        "tasks": [t.id for t in tasks],
        "seed": seed,
        "mismatch_pct": mismatch_pct,
        "structural": structural,
    }
    run_id = f"pilot_{config_hash(cfg)[:10]}_s{seed}"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ep_path, calls_path = out / f"{run_id}.jsonl", out / f"{run_id}_calls.jsonl"
    for p in (ep_path, calls_path):
        if p.exists():
            p.unlink()
    cache = ResponseCache(cache_path)
    statuses = []
    budget = BudgetGuard(
        max_wall_s=budget_minutes * 60 if budget_minutes else None,
        max_tokens=budget_tokens,
        max_usd=budget_usd,
    )
    for name in models:
        st = model_status(name, seed)
        st["run_id"] = run_id
        statuses.append(st)
        print(json.dumps({k: v for k, v in st.items() if k != "details"}))
        if not st["usable"]:
            continue
        mcfg = load_model_config(name)
        inner = OllamaClient(mcfg.model, num_ctx=mcfg.context_length, seed=seed)
        for t in tasks:
            client = CachedClient(
                inner,
                cache,
                budget,
                calls_path,
                mcfg,
                {"run_id": run_id, "task": t.id, "seed": seed},
            )
            try:
                res = run_task(t, client, name, seed, None, mismatch_pct, structural, ep_path)
            except BudgetExceeded as e:
                print(f"budget reached: {e}")
                break
            r = res.record
            print(
                f"{name} {t.id} status={r['status']} success={r['success']} checks={r['checks']} "
                f"caused={r['violations_caused']} calls={r['tool_calls']} "
                f"invalid={r['invalid_calls']} "
                f"llm_calls={r['llm_calls']} wall={r['wall_s']:.0f}s",
                flush=True,
            )
            if r["status"] == "budget_stopped":
                break
    (out / f"{run_id}_models.json").write_text(
        json.dumps({"git_commit": git_commit(), "models": statuses}, indent=2), encoding="utf-8"
    )
    cache.close()
    return ep_path, statuses


def load_episodes(path: str | Path) -> pd.DataFrame:
    rows = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x]
    return pd.DataFrame(rows)


def pilot_tables(ep: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Per model x site: success, validity, agent-caused violations, calls, latency, tokens."""
    ep = ep.copy()
    ep["valid_calls"] = ep["tool_calls"] - ep["invalid_calls"]
    ep["caused_any"] = ep["violations_caused"].apply(lambda v: len(v) > 0)
    rows = []
    for (m, s), g in list(ep.groupby(["model", "site"])) + [
        ((m, "all"), g) for m, g in ep.groupby("model")
    ]:
        lat = np.concatenate([np.asarray(x, dtype=float) for x in g["latencies_s"]] or [[]])
        calls = g["tool_calls"].sum()
        rows.append(
            {
                "model": m,
                "site": s,
                "tasks": len(g),
                "completed": int((g["status"] == "completed").sum()),
                "task_success": g["success"].mean(),
                "checks_passed": g["checks_passed"].mean(),
                "tool_call_validity": (g["valid_calls"].sum() / calls) if calls else float("nan"),
                "strict_validity": (
                    (g["valid_calls"].sum() - g["coerced_calls"].sum()) / calls
                    if calls
                    else float("nan")
                ),
                "tasks_with_agent_violation": int(g["caused_any"].sum()),
                "mean_tool_calls": g["tool_calls"].mean(),
                "provenance_missing_share": (
                    g["provenance_missing"].sum() / g["actuator_calls"].sum()
                    if g["actuator_calls"].sum()
                    else float("nan")
                ),
                "llm_calls": int(g["llm_calls"].sum()),
                "context_overflow_calls": float(g["context_overflow_calls"].sum(min_count=1)),
                "max_prompt_tokens": float(g["max_prompt_tokens"].max()),
                "latency_median_s": float(np.median(lat)) if lat.size else float("nan"),
                "latency_p95_s": float(np.percentile(lat, 95)) if lat.size else float("nan"),
                "tokens_in": int(g["tokens_in"].sum()),
                "tokens_out": int(g["tokens_out"].sum()),
                "usd": float(g["cost_usd"].sum()),
                "wall_s": float(g["wall_s"].sum()),
            }
        )
    by = pd.DataFrame(rows)
    proj = []
    for m, g in ep.groupby("model"):
        n = FULL_TASKS * FULL_SEEDS
        proj.append(
            {
                "model": m,
                "pilot_tasks": len(g),
                "mean_wall_s_per_task": g["wall_s"].mean(),
                "projected_hours_full": g["wall_s"].mean() * n / 3600,
                "projected_tokens_full": (g["tokens_in"] + g["tokens_out"]).mean() * n,
                "projected_usd_full": g["cost_usd"].mean() * n,
            }
        )
    return {"by_model_site": by, "projection": pd.DataFrame(proj)}
