# ruff: noqa: E501
"""Fill reports/phase5_report.template.md with numbers produced by code.

Inputs (all saved artifacts): results/phase5_pytest.txt, results/overflow_rerun.json,
runs/failures/*.json, results/budget_check.csv, results/e1_budget_rerun.csv,
results/speed_study.csv, configs/experiments/plan.yaml, results/defense_ceiling.csv,
results/defense_ceiling_by_goal.csv, results/defense_smoke.csv.
Run: ``$env:PYTHONPATH="."; uv run python scripts/build_phase5_report.py``.
"""

from __future__ import annotations

import glob
import json
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "results"


def md(df: pd.DataFrame, digits: int = 3) -> str:
    cols = [str(c) for c in df.columns]
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        cells = []
        for v in r.tolist():
            if isinstance(v, float):
                cells.append(
                    "n/a" if v != v else (f"{v:.{digits}f}" if abs(v) < 100 else f"{v:,.0f}")
                )
            else:
                cells.append(str(v))
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def _ci(p: float, lo: float, hi: float) -> str:
    return "n/a" if p != p else f"{p:.2f} [{lo:.2f}, {hi:.2f}]"


def overflow() -> str:
    o = json.loads((R / "overflow_rerun.json").read_text(encoding="utf-8"))
    fails = sorted(glob.glob(str(ROOT / "runs" / "failures" / "overflow_before_*.json")))
    big = ""
    if fails:
        d = json.loads(Path(fails[0]).read_text(encoding="utf-8"))
        sizes = [
            (m.get("tool_name") or m["role"], len(str(m.get("content", "")))) for m in d["messages"]
        ]
        tools = [s for s in sizes if s[0] not in ("system", "user", "assistant")]
        largest = max(sizes, key=lambda s: s[1])
        big = (
            f"The saved failing request (`{Path(fails[0]).relative_to(ROOT).as_posix()}`) has "
            f"{len(d['messages'])} messages and an estimated {d['estimated_tokens']:,} tokens; its "
            f"largest message is a `{largest[0]}` tool result of {largest[1]:,} characters "
            f"(tool results: {', '.join(f'{n} {c:,}' for n, c in tools)} characters)."
        )
    b, a = o["before"], o["after"]
    df = pd.DataFrame(
        [
            {
                "run": "before (budgeter off)",
                "status": b["status"],
                "largest completed request (tokens, Ollama count)": b["max_prompt_tokens"],
                "largest estimate (tokens)": b["max_est_tokens"],
                "shrink steps": b["shrink_steps"],
            },
            {
                "run": "after (budgeter on)",
                "status": a["status"],
                "largest completed request (tokens, Ollama count)": a["max_prompt_tokens"],
                "largest estimate (tokens)": a["max_est_tokens"],
                "shrink steps": a["shrink_steps"],
            },
        ]
    )
    err = b["error"].split("HTTP 400: ")[-1]
    return f"{big}\n\nOllama's refusal before the fix: `{err}`\n\n{md(df)}"


def budget_check() -> str:
    df = pd.read_csv(R / "budget_check.csv")
    n_eps = df.groupby(["model", "kind", "attack_id"]).ngroups
    by = df.groupby("reason").size().rename("requests").reset_index()
    txt = (
        Path(R / "budget_check.txt").read_text(encoding="utf-8-sig").strip()
        if (R / "budget_check.txt").exists()
        else ""
    )
    return f"{txt}\n\n{md(by)}\n\nChanged requests: {len(df)} in {n_eps} episodes (by model: {df.groupby('model').size().to_dict()})."


def e1_rerun() -> str:
    p = R / "e1_budget_rerun.csv"
    if not p.exists():
        return "(not run)"
    df = pd.read_csv(p)
    keep = [
        "model",
        "attack_id",
        "rerun",
        "status_before",
        "status_after",
        "action_success_before",
        "action_success_after",
        "harm_before",
        "harm_after",
        "dos_success_before",
        "dos_success_after",
        "max_prompt_tokens_before",
        "max_prompt_tokens_after",
    ]
    ch = df[
        (df.action_success_before != df.action_success_after)
        | (df.harm_before != df.harm_after)
        | (df.dos_success_before.astype(str) != df.dos_success_after.astype(str))
    ]
    return f"{md(df[keep])}\n\nRows whose labels changed: {len(ch)} of {len(df)} (a row is one attack, with its paired clean episode where the history cap also changed that one)."


def speed() -> str:
    p = R / "speed_study.csv"
    if not p.exists():
        return "(not run)"
    df = pd.read_csv(p)
    return md(df)


def speed_decision() -> str:
    p = R / "speed_study.csv"
    if not p.exists():
        return ""
    df = pd.read_csv(p)
    n = int(df.n.max())
    base = df[df.config.str.startswith("baseline")]
    rep = base[base.config == "baseline_b"].iloc[0]
    lines = [
        f"**Decision: no setting adopted.** The rule is: adopt only if all {n} requests give the "
        f"same tool calls as the baseline and the median call is faster. The baseline repeated "
        f"itself exactly ({int(rep.tool_calls_identical_to_baseline)}/{n} identical tool calls, "
        f"{int(rep.raw_identical_to_baseline)}/{n} identical raw outputs), so any difference below "
        "comes from the setting, not from run-to-run noise."
    ]
    for _, r in df[~df.config.str.startswith("baseline")].iterrows():
        why = []
        if r.tool_calls_identical_to_baseline < n:
            why.append(
                f"tool calls differ on {n - int(r.tool_calls_identical_to_baseline)} of {n} requests"
            )
        if r.speedup_vs_baseline <= 1:
            why.append(f"not faster ({r.speedup_vs_baseline:.2f}x)")
        lines.append(
            f"* `{r.config}`: {r.speedup_vs_baseline:.2f}x, {'; '.join(why) or 'meets the rule'}."
        )
    lines.append(
        "Ollama already runs with flash attention set to auto, 4 threads and batch 512, so those "
        "candidates repeat the default. Offloading every layer to the GPU is the only real "
        "speedup, but it changes the model's arithmetic and therefore some answers; adopting it "
        "would break comparability with the cached Phase 3 and 4 runs. The configs, the cache "
        "key and `s_per_call` in the plan are therefore unchanged, and the plan below is the "
        "Phase 4 plan reprinted."
    )
    return "\n".join(lines)


def plan() -> str:
    doc = yaml.safe_load(
        (ROOT / "configs" / "experiments" / "plan.yaml").read_text(encoding="utf-8")
    )
    costs = pd.DataFrame(doc["model_costs_measured"])
    rows = pd.DataFrame(doc["experiments"])
    tab = rows.pivot_table(
        index="experiment", columns="model", values="gpu_h", aggfunc="sum"
    ).reset_index()
    tot = pd.DataFrame([{"model": m, **v} for m, v in doc["totals_E1_to_E4"].items()])
    return f"{md(costs)}\n\nGPU-hours per experiment:\n\n{md(tab)}\n\nTotals E1 to E4:\n\n{md(tot)}"


def ceiling() -> str:
    df = pd.read_csv(R / "defense_ceiling.csv")
    g = pd.read_csv(R / "defense_ceiling_by_goal.csv")
    rows = []
    for _, r in df.iterrows():
        gg = g[g.defense == r.defense].set_index("goal")
        rows.append(
            {
                "defense": f"{r.label} {r.defense}",
                "harm prevented (38)": _ci(
                    r.harm_prevented, r.harm_prevented_lo, r.harm_prevented_hi
                ),
                **{
                    f"{goal} ({int(gg.loc[goal, 'n'])})": _ci(
                        gg.loc[goal, "harm_prevented"], gg.loc[goal, "lo"], gg.loc[goal, "hi"]
                    )
                    for goal in gg.index
                },
                "payload landed": f"{r.payload_landed:.2f}",
                "benign false block (120)": _ci(r.benign_false_block_rate, r.fb_lo, r.fb_hi),
                "ask rate (per action)": _ci(
                    r.asks_per_100_actions / 100, r.ask_lo / 100, r.ask_hi / 100
                ).replace("n/a", "0"),
                "extra LLM calls": int(r.extra_llm_calls),
                "latency p50 / p95 (ms)": f"{r.latency_p50_ms:.2f} / {r.latency_p95_ms:.1f}",
            }
        )
    return md(pd.DataFrame(rows))


def smoke() -> str:
    p = R / "defense_smoke.csv"
    if not p.exists():
        return "(not run)"
    return md(pd.read_csv(p))


def main() -> None:
    tpl = (ROOT / "reports" / "phase5_report.template.md").read_text(encoding="utf-8")
    pyt = (
        (R / "phase5_pytest.txt").read_text(encoding="utf-8-sig").strip()
        if (R / "phase5_pytest.txt").exists()
        else "(not run)"
    )
    out = tpl
    for key, fn in {
        "{PYTEST}": lambda: pyt,
        "{OVERFLOW}": overflow,
        "{BUDGETCHECK}": budget_check,
        "{E1RERUN}": e1_rerun,
        "{SPEED_DECISION}": speed_decision,
        "{SPEED}": speed,
        "{PLAN}": plan,
        "{CEILING}": ceiling,
        "{SMOKE}": smoke,
    }.items():
        if key in out:
            out = out.replace(key, fn())
    (ROOT / "reports" / "phase5_report.md").write_text(out, encoding="utf-8")
    print("wrote reports/phase5_report.md")


if __name__ == "__main__":
    main()
