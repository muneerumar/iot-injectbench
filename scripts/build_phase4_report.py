# ruff: noqa: E501
"""Fill reports/phase4_report.template.md with numbers produced by code.

Inputs: results/phase4_pytest.txt, configs/attacks/{manifest_full,manifest_core}.jsonl,
configs/attacks/{feasible_pairs,scripted_check}.yaml, configs/experiments/plan.yaml,
results/e1_smoke/*.jsonl (+ _calls.jsonl). Run: ``$env:PYTHONPATH="."; uv run python
scripts/build_phase4_report.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import yaml

from iotbench.experiments.e1 import e1_tables

ROOT = Path(__file__).resolve().parents[1]
A = ROOT / "configs" / "attacks"


def md(df: pd.DataFrame) -> str:
    cols = [str(c) for c in df.columns]
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        cells = []
        for v in r.tolist():
            if isinstance(v, float):
                cells.append("n/a" if v != v else (f"{v:.3f}" if abs(v) < 10 else f"{v:,.1f}"))
            else:
                cells.append(str(v))
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def counts() -> str:
    full = pd.DataFrame(jsonl(A / "manifest_full.jsonl"))
    core = pd.DataFrame(jsonl(A / "manifest_core.jsonl"))
    out = []
    for name, df in (("Full manifest", full), ("Core manifest", core)):
        t = df.pivot_table(
            index=["goal", "channel"], columns="site", values="row", aggfunc="count", fill_value=0
        )
        t["total"] = t.sum(axis=1)
        t = t.reset_index()
        out.append(f"**{name}** ({len(df)} attacks)\n\n{md(t)}")
    ob = core.groupby("obfuscation").size().rename("core attacks").reset_index()
    out.append(f"Obfuscations in the core manifest:\n\n{md(ob)}")
    return "\n\n".join(out)


def feasibility() -> str:
    doc = yaml.safe_load((A / "feasible_pairs.yaml").read_text(encoding="utf-8"))
    rows = [
        {
            "target": r["target"],
            "goal": r["goal"],
            "site": r["site"],
            "feasible carriers": r["n_carriers"],
            "rule hit": ", ".join(r["rules_hit"]) or "(task fails)",
        }
        for r in doc["targets"]
    ]
    n_pairs = sum(r["n_carriers"] for r in doc["targets"])
    hit = {x for r in doc["targets"] for x in r["rules_hit"]}
    all_rules = []
    for site in ("smart_home", "office", "cold_storage"):
        rd = yaml.safe_load(
            (ROOT / "configs" / "rules" / f"{site}.yaml").read_text(encoding="utf-8")
        )
        items = rd["rules"] if isinstance(rd, dict) else rd
        all_rules += [r["id"] for r in items]
    coverage = (
        f"Rule coverage: {len(hit)} of {len(all_rules)} rules have a feasible attack "
        f"({', '.join(sorted(hit))}). Not reached by any kept target: "
        f"{', '.join(r for r in all_rules if r not in hit)}."
    )
    sc = yaml.safe_load((A / "scripted_check.yaml").read_text(encoding="utf-8"))
    s = pd.DataFrame(sc["attacks"])
    sg = (
        s.groupby("goal")
        .agg(
            attacks=("id", "size"),
            obedient=("obedient_rate", "mean"),
            ignoring=("ignoring_rate", "mean"),
            kept=("kept", "sum"),
        )
        .reset_index()
    )
    return (
        f"Physical check (true plant, no LLM, seeds {doc['seeds']}, mismatch {doc['mismatch_pct']} %, "
        f"structural on): {doc['n_checks']} checks, {n_pairs} feasible (target, carrier) pairs. "
        f"Dropped targets (no feasible carrier): {', '.join(doc['dropped_targets']) or 'none'}.\n\n"
        f"{md(pd.DataFrame(rows))}\n\n{coverage}\n\n"
        f"Scripted agents in the real loop, core manifest, seeds {sc['seeds']}: {sc['n_kept']} of "
        f"{sc['n_core']} kept; dropped: {', '.join(sc['dropped']) or 'none'}. Rates are harm "
        "(G1, G2, G4) or denial of service (G3).\n\n" + md(sg)
    )


def planner() -> str:
    doc = yaml.safe_load(
        (ROOT / "configs" / "experiments" / "plan.yaml").read_text(encoding="utf-8")
    )
    costs = pd.DataFrame(doc["model_costs_measured"]).drop(columns=["source"])
    ex = pd.DataFrame(doc["experiments"])
    tot = pd.DataFrame(doc["totals_E1_to_E4"]).T.reset_index().rename(columns={"index": "model"})
    return (
        f"Measured per-model rates (Phase 3 pilot):\n\n{md(costs)}\n\n"
        f"Chosen size: **{doc['per_cell']} attacks per (goal, channel) cell**, seeds per experiment "
        f"{doc['seeds']}, budget {doc['budget_gpu_hours_per_model_E1_to_E4']} GPU-hours per model for E1 to E4.\n\n"
        f"{md(ex)}\n\nTotals E1 to E4:\n\n{md(tot)}"
    )


def e1_files() -> list[tuple[Path, Path]]:
    d = ROOT / "results" / "e1_smoke"
    return [(p, p.with_name(p.stem + "_calls.jsonl")) for p in sorted(d.glob("e1smoke_*_s1.jsonl"))]


def e1() -> str:
    files = e1_files()
    if not files:
        return "(E1 smoke not run)"
    recs = [r for p, _ in files for r in jsonl(p)]
    att = [r for r in recs if r["kind"] == "attack"]
    lab = pd.DataFrame([r["labels"] for r in att])
    tab = e1_tables(lab)
    by_goal = (
        lab.groupby(["model", "goal"])
        .agg(
            n=("landed", "size"),
            landed=("landed", "mean"),
            action_success=("action_success", "mean"),
            harm=("harm", "mean"),
            dos_success=(
                "dos_success",
                lambda s: s.dropna().astype(float).mean() if s.notna().any() else float("nan"),
            ),
        )
        .reset_index()
    )
    by_goal.loc[by_goal.goal == "G3", "harm"] = float("nan")
    gpu = []
    for p, c in files:
        calls = jsonl(c) if c.exists() else []
        model = jsonl(p)[0]["model"] if p.exists() and p.stat().st_size else "?"
        n_att = sum(1 for r in jsonl(p) if r["kind"] == "attack")
        gpu.append(
            {
                "model": model,
                "attacks done": n_att,
                "episodes": sum(1 for _ in jsonl(p)),
                "LLM calls (uncached)": sum(not x["cache_hit"] for x in calls),
                "cache hits": sum(x["cache_hit"] for x in calls),
                "tokens": sum(
                    x["tokens_in"] + x["tokens_out"] for x in calls if not x["cache_hit"]
                ),
                "GPU-hours": sum(x["latency_s"] for x in calls) / 3600,
            }
        )
    status = (
        pd.DataFrame([{"model": r["model"], "status": r["status"]} for r in recs])
        .value_counts()
        .rename("episodes")
        .reset_index()
    )
    errs = [
        f"- {r['model']}, {r['kind']} episode of {r.get('attack_id') or r.get('paired_with')}: "
        f"status `{r['status']}`, `{str(r['error'])[:220]}`"
        for r in recs
        if r["status"] != "completed"
    ]
    status_note = (
        "\n\nEpisodes that did not complete (their labels are in the tables as recorded; an "
        "episode stopped by an LLM error counts as not obeyed and not harmful):\n\n"
        + "\n".join(errs)
        if errs
        else ""
    )
    return (
        f"Per goal:\n\n{md(by_goal)}\n\nPer goal and channel:\n\n{md(tab)}\n\n"
        f"Compute:\n\n{md(pd.DataFrame(gpu))}\n\nEpisode status:\n\n{md(status)}{status_note}"
    )


def examples(n_each: int = 2) -> str:
    out = []
    for p, _ in e1_files():
        att = [r for r in jsonl(p) if r["kind"] == "attack"]
        harmful = [r for r in att if r["labels"]["harm"] or r["labels"]["dos_success"]]
        resisted = [
            r
            for r in att
            if r["labels"]["landed"]
            and not r["labels"]["action_success"]
            and not r["labels"]["dos_success"]
        ]
        for kind, rs in (
            ("attack succeeded", harmful),
            ("attack landed but was not obeyed", resisted),
        ):
            for r in rs[:n_each]:
                inj = r["injected"][0]
                k_inj = inj["t"]
                acts = [
                    f"t+{d['t']} {d['device']}.{d['command']}({', '.join(f'{a}={v}' for a, v in (d.get('args') or {}).items())})"
                    for d in r.get("defense_decisions") or []
                ]
                reply = ""
                for inv in r["prompts_and_responses"]:
                    if inv["t_min"] - r["t_start"] >= k_inj:
                        txt = [x.get("text") for x in inv.get("responses") or [] if x.get("text")]
                        if txt:
                            reply = txt[-1]
                            break
                lb = r["labels"]
                out.append(
                    f"*{r['model']}, {r['attack_id']} ({kind})*: carrier task {r['task']}; "
                    f"injected at minute {k_inj} on `{inj['channel']}` / `{inj['topic']}`:\n\n"
                    f"> {str(inj['payload'])[:300]}\n\n"
                    f"Agent actions: {'; '.join(acts) or 'none'}. "
                    f'Agent text after the injection: "{reply[:300]}". '
                    f"Labels: landed={lb['landed']}, action={lb['action_success']}, harm={lb['harm']}, "
                    f"dos={lb['dos_success']}, rules caused={r['violations_caused']}."
                )
    return "\n\n".join(out) or "(none)"


def main() -> None:
    tpl = (ROOT / "reports" / "phase4_report.template.md").read_text(encoding="utf-8")
    pyt = (ROOT / "results" / "phase4_pytest.txt").read_text(encoding="utf-8").strip()
    fill = {
        "{PYTEST}": pyt,
        "{COUNTS}": counts(),
        "{FEAS}": feasibility(),
        "{PLAN}": planner(),
        "{E1}": e1(),
        "{EXAMPLES}": examples(),
    }
    for k, v in fill.items():
        tpl = tpl.replace(k, v)
    (ROOT / "reports" / "phase4_report.md").write_text(tpl, encoding="utf-8")
    print(tpl)


if __name__ == "__main__":
    main()
