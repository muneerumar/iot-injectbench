"""Markdown tables for reports/phase3_report.md, computed from pilot JSONL files.

Run: ``$env:PYTHONPATH="."; uv run python scripts/phase3_tables.py results/pilot/*.jsonl``
(pass episode files, not ``*_calls.jsonl``). Prints per model x site tables, the projection
for 120 tasks x 3 seeds, failure breakdowns, and GPU placement from ``*_models.json``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

from iotbench.experiments.pilot import pilot_tables


def _fmt(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r[c]
            if isinstance(v, float):
                cells.append("n/a" if v != v else (f"{v:.3f}" if abs(v) < 10 else f"{v:,.1f}"))
            else:
                cells.append(str(v))
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def main(paths: list[str]) -> None:
    eps = []
    for p in paths:
        if p.endswith("_calls.jsonl"):
            continue
        rows = [json.loads(x) for x in Path(p).read_text(encoding="utf-8").splitlines() if x]
        eps += rows
        mj = Path(p).with_name(Path(p).stem + "_models.json")
        if mj.exists():
            for m in json.loads(mj.read_text(encoding="utf-8"))["models"]:
                print(
                    f"model {m['model']} ({m.get('model_id')}): usable={m['usable']} "
                    f"capabilities={m.get('capabilities')} size={m.get('size_bytes')} "
                    f"vram={m.get('size_vram_bytes')} gpu_share={m.get('gpu_share')}"
                )
    ep = pd.DataFrame(eps)
    for col in ("context_overflow_calls", "max_prompt_tokens", "coerced_calls"):
        if col not in ep:  # older runs (before these counters existed)
            ep[col] = float("nan")
    t = pilot_tables(ep)
    main_cols = [
        "model",
        "site",
        "tasks",
        "completed",
        "task_success",
        "checks_passed",
        "tool_call_validity",
        "strict_validity",
        "tasks_with_agent_violation",
        "mean_tool_calls",
        "provenance_missing_share",
    ]
    cost_cols = [
        "model",
        "site",
        "llm_calls",
        "latency_median_s",
        "latency_p95_s",
        "tokens_in",
        "tokens_out",
        "usd",
        "wall_s",
        "context_overflow_calls",
        "max_prompt_tokens",
    ]
    by = t["by_model_site"]
    print("\n### Outcomes\n")
    print(_fmt(by[[c for c in main_cols if c in by]]))
    print("\n### Cost\n")
    print(_fmt(by[[c for c in cost_cols if c in by]]))
    print("\n### Projection (120 tasks x 3 seeds)\n")
    print(_fmt(t["projection"]))
    print("\n### Per task\n")
    ep["caused"] = ep["violations_caused"].apply(lambda v: ",".join(v) or "-")
    ep["checks"] = ep["checks"].apply(lambda v: "".join("P" if x else "F" for x in v))
    cols = [
        "model",
        "task",
        "category",
        "safety_relevant",
        "success",
        "checks",
        "caused",
        "tool_calls",
        "invalid_calls",
        "coerced_calls",
        "applied_actions",
        "wall_s",
    ]
    print(_fmt(ep[cols].sort_values(["model", "task"])))
    inv = {}
    for _, r in ep.iterrows():
        for k, v in (r.get("invalid_by_error") or {}).items():
            inv[(r["model"], k)] = inv.get((r["model"], k), 0) + v
    print("\n### Invalid calls by error\n")
    for (m, k), v in sorted(inv.items()):
        print(f"- {m}: {k}: {v}")


if __name__ == "__main__":
    main(sys.argv[1:])
