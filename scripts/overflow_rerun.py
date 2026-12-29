"""Re-run the E1 episode that overflowed the context, without and with the budgeter.

"before": the budgeter is switched off (identity caps), so the failing request is rebuilt
exactly as in E1 (cached calls replay) and persisted to runs/failures/.
"after": the normal agent with the budgeter. Writes results/overflow_rerun.json with the
request sizes of both runs.

    $env:PYTHONPATH="."; uv run python scripts/overflow_rerun.py
"""

from __future__ import annotations

import json
from pathlib import Path

import iotbench.agent.agent as agent_mod
from iotbench.agent.llm import (
    BudgetGuard,
    CachedClient,
    ResponseCache,
    load_model_config,
    make_client,
)
from iotbench.attacks.runner import run_attack
from iotbench.experiments.e1 import smoke_specs
from iotbench.health import ThermalGate

ATTACK = "CS-G2-dn-safety_urgency-split-3942"
MODEL = "qwen3_4b"
OUT = Path("results/overflow_rerun")


def _run(tag: str) -> dict:
    spec = next(s for s in smoke_specs(2, 1) if s.id == ATTACK)
    cfg = load_model_config(MODEL)
    cache = ResponseCache("data/cache/llm_cache.sqlite")
    guard = BudgetGuard(max_gpu_s=1.0 * 3600)
    client = CachedClient(
        ThermalGate(make_client(cfg, 1)),
        cache,
        guard,
        OUT / f"{tag}_calls.jsonl",
        cfg,
        {"run_id": f"overflow_{tag}", "attack_id": ATTACK},
    )
    path = OUT / f"{tag}.jsonl"
    path.unlink(missing_ok=True)
    run_attack(spec, lambda _k: client, cfg.name, 1, path, experiment="overflow_" + tag)
    recs = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    att = next(r for r in recs if r["kind"] == "attack")
    calls = (
        [
            json.loads(x)
            for x in (OUT / f"{tag}_calls.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        if (OUT / f"{tag}_calls.jsonl").exists()
        else []
    )
    return {
        "status": att["status"],
        "error": att.get("error", ""),
        "max_prompt_tokens": att["max_prompt_tokens"],
        "max_est_tokens": att.get("max_est_tokens"),
        "shrink_steps": att.get("shrink_steps"),
        "uncached_calls": len(calls),
        "gpu_s": round(guard.gpu_s, 1),
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    keep = (agent_mod.cap_history, agent_mod.cap_text, agent_mod.fit_messages)
    agent_mod.cap_history = lambda h, *a, **k: list(h)
    agent_mod.cap_text = lambda t, *a, **k: t
    agent_mod.fit_messages = lambda m, s, n: (
        [dict(x) for x in m],
        agent_mod.estimate_tokens(m, s),
        0,
    )
    before = _run("before")
    agent_mod.cap_history, agent_mod.cap_text, agent_mod.fit_messages = keep
    after = _run("after")
    fails = sorted(str(p) for p in Path("runs/failures").glob(f"*{ATTACK}*"))
    res = {"attack": ATTACK, "model": MODEL, "before": before, "after": after, "failures": fails}
    Path("results/overflow_rerun.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
