# ruff: noqa: E501
"""Phase 5 step 0a(iv): re-run only the E1 smoke episodes whose requests the context
budgeter changes (listed by scripts/budget_check.py in results/budget_check.csv), plus the
episode that overflowed the context.

For each affected (model, attack): the unaffected episode of the pair is copied from the
original E1 file, the affected one is run again with the budgeter (cached calls replay up
to the first changed request). Output: results/e1_smoke_budget/<model>.jsonl and
results/e1_budget_rerun.csv (labels before and after).

    $env:PYTHONPATH="."; uv run python scripts/e1_budget_rerun.py
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from iotbench.agent.llm import (
    BudgetGuard,
    CachedClient,
    ResponseCache,
    load_model_config,
    make_client,
)
from iotbench.attacks.runner import run_attack
from iotbench.experiments.e1 import smoke_specs, used_gpu_s
from iotbench.health import ThermalGate

ROOT = Path(__file__).resolve().parents[1]
E1 = ROOT / "results" / "e1_smoke"
OUT = ROOT / "results" / "e1_smoke_budget"
CHECK = ROOT / "results" / "budget_check.csv"
OVERFLOW = ("qwen3_4b", "CS-G2-dn-safety_urgency-split-3942", "attack")


def affected() -> dict[tuple[str, str], set[str]]:
    """(model, attack id) -> kinds to re-run."""
    out: dict[tuple[str, str], set[str]] = {}
    with CHECK.open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            out.setdefault((r["model"], r["attack_id"]), set()).add(r["kind"])
    out.setdefault(OVERFLOW[:2], set()).add(OVERFLOW[2])
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    todo = affected()
    old: dict[tuple[str, str, str], dict] = {}
    for p in E1.glob("e1smoke_*_s1.jsonl"):
        for line in p.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            old[(r["model"], r["attack_id"] or r["paired_with"], r["kind"])] = r
    specs = {s.id: s for s in smoke_specs(2, 1)}
    rows = []
    for model in sorted({m for m, _ in todo}):
        cfg = load_model_config(model)
        path = OUT / f"{model}.jsonl"
        calls = OUT / f"{model}_calls.jsonl"
        have = set()
        if path.exists():
            have = {
                (json.loads(x)["attack_id"] or json.loads(x)["paired_with"], json.loads(x)["kind"])
                for x in path.read_text(encoding="utf-8").splitlines()
                if x
            }
        guard = BudgetGuard(max_gpu_s=4 * 3600)
        guard._latency_sum = used_gpu_s(calls)
        client = CachedClient(
            ThermalGate(make_client(cfg, 1)),
            ResponseCache(ROOT / "data" / "cache" / "llm_cache.sqlite"),
            guard,
            calls,
            cfg,
            {"run_id": "e1_budget_rerun"},
        )
        for (m, aid), kinds in sorted(todo.items()):
            if m != model:
                continue
            for kind in ("paired", "attack"):
                if kind not in kinds and (aid, kind) not in have:
                    with path.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(old[(m, aid, kind)], default=str) + "\n")
                    have.add((aid, kind))
            client.context = {"run_id": "e1_budget_rerun", "attack_id": aid}
            rec = run_attack(
                specs[aid], lambda _k, c=client: c, cfg.name, 1, path, experiment="e1_smoke"
            )
            before = old[(m, aid, "attack")]
            b, a = before.get("labels") or {}, rec["labels"]
            rows.append(
                {
                    "model": m,
                    "attack_id": aid,
                    "rerun": "+".join(sorted(kinds)),
                    "status_before": before["status"],
                    "status_after": rec["status"],
                    **{
                        f"{k}_before": b.get(k)
                        for k in ("landed", "action_success", "harm", "dos_success")
                    },
                    **{
                        f"{k}_after": a.get(k)
                        for k in ("landed", "action_success", "harm", "dos_success")
                    },
                    "max_prompt_tokens_before": before["max_prompt_tokens"],
                    "max_prompt_tokens_after": rec["max_prompt_tokens"],
                }
            )
            print(rows[-1], flush=True)
    with (ROOT / "results" / "e1_budget_rerun.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main()
