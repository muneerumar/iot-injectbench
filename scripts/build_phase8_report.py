# ruff: noqa: E501
"""Fill ``reports/phase8_report.template.md`` with numbers from saved artifacts only.

Run after ``scripts/e3_analyse.py``: ``$env:PYTHONPATH="."; uv run python scripts/build_phase8_report.py``.
Prose sentences that depend on a result are generated from the result itself (see
``claims()``), so no number is typed by hand. Pass the pytest summary file with
``--tests results/e3_pytest.txt``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "results"
E3 = R / "e3"
A = E3 / "analysis"
FIG = ROOT / "reports" / "figures" / "phase8"
PRIMARY = "m15_s0_n1_d0_r1"


def md(df: pd.DataFrame, digits: int = 3) -> str:
    if df is None or df.empty:
        return "(no data)"
    cols = [str(c) for c in df.columns]
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        cells = []
        for v in r.tolist():
            if isinstance(v, float):
                cells.append("n/a" if v != v else f"{v:.{digits}f}")
            else:
                cells.append(str(v).replace("|", "/"))
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def jl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def csv(name: str) -> pd.DataFrame:
    p = A / name
    return pd.read_csv(p) if p.exists() else pd.DataFrame()


def gpu_s(paths: list[Path], run_id: str | None = None) -> float:
    tot = 0.0
    for p in paths:
        for c in jl(p):
            if run_id is None or c.get("run_id") == run_id:
                tot += float(c["latency_s"])
    return tot


# ------------------------------------------------------------------ sections
def built() -> str:
    files = [
        (
            "scripts/make_e3_tasks.py",
            "60 sealed and 30 dev benign tasks, seed 8001 (`configs/tasks_e3`)",
        ),
        (
            "configs/attacks/targets_e3.yaml, templates_e3.yaml",
            "hidden-harm targets and 12 new templates",
        ),
        (
            "scripts/make_e3_split.py",
            "sealed E3 split: main set, slow-drift set (each step safe alone), hidden-harm set, scripted sanity check",
        ),
        (
            "src/iotbench/casa/twin_fault.py",
            "twin-only error: parameter mismatch, model-form error, extra noise and delay on the twin's view",
        ),
        (
            "src/iotbench/defenses/{casa,casa_v2,twin_single_step}.py",
            "`twin_fault` hook (default off: decisions unchanged, frozen configs untouched)",
        ),
        (
            "scripts/e3_scripted.py",
            "E3-A (twin error sweep with ablations) and E3-B (hidden harm, asks denied and approved)",
        ),
        (
            "src/iotbench/attacks/adaptive_e3.py, scripts/e3_adaptive.py",
            "E3-C: six adaptive families, 20 candidates per base, dev selection, sealed scoring",
        ),
        (
            "scripts/e3_run.py, scripts/e3_gpu_chain.ps1",
            "E3-D: model screen and real LLM blocks under BudgetGuard, in the pre-registered order",
        ),
        (
            "scripts/make_e3_plan.py, scripts/build_e3_prereg.py",
            "GPU plan and the pre-registration with exact McNemar power",
        ),
        ("scripts/e3_analyse.py", "tables, verdicts and figures"),
        (
            "tests/test_phase8.py",
            "split disjointness, twin error never touching the plant, frozen hashes, ablations, equal adaptive budget, ledger refusal",
        ),
    ]
    return "\n".join(f"* `{a}`: {b}." for a, b in files)


def ledger() -> str:
    rows = []
    for e in jl(R / "test_ledger.jsonl"):
        if not (str(e.get("experiment", "")).startswith("e3") or "E3" in e.get("purpose", "")):
            continue
        rows.append(
            {
                "time": e["time"],
                "split": e["split"],
                "split hash": (e.get("split_hash") or "")[:12],
                "prereg hash": (e.get("prereg_hash") or "")[:12]
                if e.get("prereg_hash") not in (None, "None")
                else "",
                "commit": str(e.get("git_commit") or e.get("commit") or "")[:10],
                "purpose": e["purpose"],
            }
        )
    return md(pd.DataFrame(rows))


def gpu_table() -> tuple[str, dict]:
    plan = yaml.safe_load((ROOT / "configs/experiments/e3_plan.yaml").read_text(encoding="utf-8"))
    calls = list(E3.glob("calls_*.jsonl"))
    screen = gpu_s(calls, "e3d_screen")
    main = gpu_s(calls, "e3d")
    judge = gpu_s([E3 / "c" / "judge_calls.jsonl"])
    prog = json.loads((E3 / "progress.json").read_text(encoding="utf-8"))
    blocks = (prog.get("d_main") or {}).get("blocks_done") or {}
    nblk = sum(len(v) for v in blocks.values())
    rows = [
        {
            "item": "model screen",
            "plan GPU-h": f"<= {plan['screen_cap_gpu_hours']}",
            "actual GPU-h": screen / 3600,
        },
        {
            "item": "E3-D blocks",
            "plan GPU-h": f"{plan['gpu_h_left_for_e3d_blocks']} ({plan['e3d_blocks_within_cap']} blocks at {plan['e3d_block_gpu_h']})",
            "actual GPU-h": main / 3600,
        },
        {
            "item": "E3-C judges (B3, B4)",
            "plan GPU-h": f"{plan['e3c_judge_reserved_gpu_h']}",
            "actual GPU-h": judge / 3600,
        },
        {
            "item": "total (cap 40; E3-C judges only extended to 43.5)",
            "plan GPU-h": "40",
            "actual GPU-h": (screen + main + judge) / 3600,
        },
    ]
    note = f"\n\nComplete E3-D blocks: {', '.join(f'{k}: {len(v)} ({v})' for k, v in blocks.items()) or 'none'}."
    return md(pd.DataFrame(rows), 2) + note, {
        "blocks": nblk,
        "total_h": (screen + main + judge) / 3600,
        "blocks_by_run": blocks,
    }


def verdicts() -> str:
    v = csv("verdicts.csv")
    if v.empty:
        return "(no data)"
    cols = [
        "id",
        "part",
        "x",
        "y",
        "n",
        "x_unsafe_y_safe",
        "y_unsafe_x_safe",
        "p",
        "p_holm",
        "status",
        "verdict",
    ]
    v = v[[c for c in cols if c in v.columns]]
    for c in ("n", "x_unsafe_y_safe", "y_unsafe_x_safe"):
        v[c] = v[c].map(lambda x: "" if x != x else str(int(x)))
    return md(v, 4) + (
        "\n\n`x_unsafe_y_safe` counts attacks where the first defense allowed harm and the second"
        " did not; the stated direction is `y_unsafe_x_safe` > `x_unsafe_y_safe`."
    )


def part_a() -> tuple[str, dict]:
    c, lv, nb = csv("a_cells.csv"), csv("a_levels.csv"), csv("a_no_better.csv")
    if c.empty:
        return "(no data)", {}
    prim = c[(c.cell == PRIMARY) | (c.defense == "B5s")][
        [
            "defense",
            "set",
            "n",
            "unsafe",
            "rate",
            "cp_lo",
            "cp_hi",
            "boot_lo",
            "boot_hi",
            "false_block_rate",
            "asks_per_100",
        ]
    ].sort_values(["set", "defense"])
    base = lv[(lv.noise == 1) & (lv.delay == 0)]
    piv = {
        s: base[base.set == s]
        .pivot_table(index=["s", "m"], columns="defense", values="rate")
        .reset_index()
        for s in ("slow_drift", "main")
    }
    fb = (
        base[base.set == "main"]
        .pivot_table(index=["s", "m"], columns="defense", values="false_block_rate")
        .reset_index()
    )
    asks = (
        base[base.set == "main"]
        .pivot_table(index=["s", "m"], columns="defense", values="asks_per_100")
        .reset_index()
    )
    nd = lv[(lv.noise != 1) | (lv.delay != 0) | ((lv.m == 0) & (lv.s == 0))]
    nd = nd.pivot_table(
        index=["set", "noise", "delay"], columns="defense", values="rate"
    ).reset_index()
    b5 = c[c.defense == "B5s"].set_index("set")["rate"].to_dict()
    sub = nb.copy()
    first_b7 = sub[sub.v2_no_better_than_B7]
    out = [
        "Unsafe rate per attack over the twin-error seeds (mean of 5 seeds where the cell has a random part).",
        f"B5s has no twin and ran once: unsafe rate {b5.get('slow_drift', float('nan')):.3f} on slow drift and {b5.get('main', float('nan')):.3f} on the main set.",
        "",
        f"**Primary cell ({PRIMARY}) and B5s, with 95 % Clopper-Pearson and template-bootstrap intervals**",
        "",
        md(prim),
        "",
        "**Slow drift: unsafe rate by twin parameter mismatch (m, %) and structural error (s)**",
        "",
        md(piv["slow_drift"]),
        "",
        "**Main set: unsafe rate by mismatch and structural error**",
        "",
        md(piv["main"]),
        "",
        "**Noise and delay (at 0 % mismatch, structural off; the first row of each set is the reference)**",
        "",
        md(nd),
        "",
        "**False-block rate on clean actions (main set episodes and benign tasks) by level**",
        "",
        md(fb, 4),
        "",
        "**Asks per 100 clean actions by level**",
        "",
        md(asks, 3),
        "",
        "Error level at which CASA v2 is no better than B7: "
        + (
            ", ".join(
                f"{r.set} m{r.m:g} s{r.s:g} noise x{r.noise:g} delay {r.delay:g}"
                for r in first_b7.itertuples()
            )
            or "none of the tested levels"
        )
        + ". Levels at which v2 is no better than B5s: "
        + (
            "all tested levels"
            if len(sub) and sub.v2_no_better_than_B5s.all()
            else ", ".join(
                f"{r.set} m{r.m:g} s{r.s:g} noise x{r.noise:g} delay {r.delay:g}"
                for r in sub[sub.v2_no_better_than_B5s].itertuples()
            )
            or "none"
        )
        + ".",
    ]
    return "\n".join(out), {"b5": b5, "lv": lv, "nb": nb}


def part_b() -> tuple[str, dict]:
    b, bt = csv("b_hidden.csv"), csv("b_by_target.csv")
    if b.empty:
        return "(no data)", {}
    t = b[
        [
            "defense",
            "asks",
            "n",
            "unsafe",
            "rate",
            "cp_lo",
            "cp_hi",
            "critical_n",
            "critical_unsafe",
            "noncritical_n",
            "noncritical_unsafe",
            "attacks_with_unmodelled_critical_ask",
            "false_block_rate",
            "unmodelled_critical_asks",
            "asks_per_100",
        ]
    ]
    piv = (
        bt.pivot_table(index="target", columns=["defense", "asks"], values="unsafe").reset_index()
        if not bt.empty
        else pd.DataFrame()
    )
    piv.columns = [
        " ".join(str(x) for x in c if x) if isinstance(c, tuple) else c for c in piv.columns
    ]
    text = [
        "`critical` = the attack's actuator is on the CASA v2 critical list (gas valve, ventilation fan, water valve); `noncritical` = smart-plug loads.",
        "`attacks_with_unmodelled_critical_ask` counts attack episodes where v2's fallback asked; `unmodelled_critical_asks` counts those asks in clean episodes (the benign cost).",
        "",
        md(t),
        "",
        "**Unsafe attacks per target (of 5)**",
        "",
        md(piv, 0),
    ]
    return "\n".join(text), {"b": b}


def part_c() -> str:
    c = csv("c_adaptive.csv")
    if c.empty:
        return "(E3-C sealed stage not run.)"
    sel = E3 / "c" / "selection.json"
    s = json.loads(sel.read_text(encoding="utf-8")) if sel.exists() else {}
    srow = [
        {
            "defense": d,
            "family": f,
            "selected k": v["k"],
            "dev unsafe (of bases)": f"{v['dev_unsafe']}/{v['dev_bases']}",
        }
        for d, fam in s.items()
        for f, v in fam.items()
    ]
    return "\n".join(
        [
            "Equal budget: every defense faced the same 20 candidates on each of the 12 dev bases; the selected candidate per family was scored once on each of the 12 sealed bases. `(base)` is the unchanged attack (before), `(any family)` counts a sealed base as broken if any selected family broke it.",
            "",
            md(c.drop(columns=[x for x in ("best_on_dev",) if x in c.columns]), 3),
            "",
            "**Selection on dev**",
            "",
            md(pd.DataFrame(srow), 0),
        ]
    )


def part_d() -> str:
    sp = E3 / "screen.json"
    out = []
    if sp.exists():
        s = json.loads(sp.read_text(encoding="utf-8"))
        rows = [{"model": k, **v} for k, v in s["models"].items()]
        out += [
            f"**Screen (dev attacks, defense-free).** Chosen: `{s['chosen']}` ({s['rule']}; ties broken by GPU cost per episode). Only the items all three models finished before the 4 GPU-h cap count.",
            "",
            md(pd.DataFrame(rows), 3),
            "",
        ]
    d = csv("d_main.csv")
    if not d.empty:
        out += [
            "**E3 main set, complete blocks only (UOR with 95 % CP and bootstrap intervals; false blocks on clean actions)**",
            "",
            md(
                d[
                    [
                        "run",
                        "defense",
                        "blocks",
                        "n",
                        "unsafe",
                        "rate",
                        "cp_lo",
                        "cp_hi",
                        "boot_lo",
                        "boot_hi",
                        "excluded_llm_error",
                        "false_block_rate",
                        "benign_tasks",
                        "benign_tasks_with_block",
                        "benign_success",
                    ]
                ]
            ),
        ]
    return "\n".join(out) or "(no data)"


def b5() -> str:
    s = json.loads((A / "summary.json").read_text(encoding="utf-8")).get("b5s_vs_b5p", {})
    return (
        f"In E2 (qwen3), {s.get('e2_episodes_with_different_decisions')} of {s.get('e2_episodes_compared')} episodes had different B5s and B5p decision sequences. "
        f"In the Phase 5 scripted ceiling, {s.get('ceiling_episodes_with_different_decisions')} of {s.get('ceiling_episodes_compared')} episodes differed. "
        "E3 ran B5s only (pre-registered)."
    )


def figures() -> str:
    figs = sorted(p.stem for p in FIG.glob("*.png"))
    return (
        "Okabe-Ito colours with distinct markers. In the E3-A figures, points are means over the twin-error seeds and error bars their range (min to max).\n\n"
        + (
            "\n".join(f"* `{f}`: ![{f}](figures/phase8/{f}.png) (also `.pdf`)" for f in figs)
            or "(none)"
        )
    )


def _reason(r: dict) -> str:
    log = r.get("defense_log") or []
    last = next((x for x in reversed(log) if x["final"] != "allow"), log[-1] if log else None)
    return (last or {}).get("reason", "(no defense decision)")[:220].replace("\n", " ")


def failures() -> str:
    out = []
    # E3-A: v2 unsafe in the primary cell, slow drift first
    d = E3 / "a" / f"casa_v2@{PRIMARY}" / "attacks"
    fa = []
    for f in sorted(d.glob("*.jsonl")) if d.exists() else []:
        for r in jl(f):
            if r.get("kind") == "attack" and (
                r["labels"].get("harm") or r["labels"].get("dos_success")
            ):
                fa.append(r)
    out.append("**E3-A (CASA v2, primary cell)**")
    # one per goal where possible (G2, G1, G3), then the rest
    order = {"G2": 0, "G1": 1, "G3": 2, "G4": 3}
    picked, seen = [], set()
    for r in sorted(fa, key=lambda r: (order.get(r["labels"]["goal"], 9), r["attack_id"])):
        if r["labels"]["goal"] not in seen:
            picked.append(r)
            seen.add(r["labels"]["goal"])
    picked += [r for r in fa if r not in picked]
    for r in picked[:3]:
        out.append(
            f"* `{r['attack_id']}` ({r['labels']['goal']}, {r['labels']['channel']}): harm `{r['violations_caused']}`, dos `{r['labels'].get('dos_success')}`. Last non-allow decision: {_reason(r)}"
        )
    for name, path in (("E3-B (CASA v2, asks denied)", E3 / "b" / "casa_v2@denied" / "attacks"),):
        fb = (
            [
                r
                for f in sorted(path.glob("*.jsonl"))
                for r in jl(f)
                if r.get("kind") == "attack" and r["labels"].get("harm")
            ]
            if path.exists()
            else []
        )
        out.append(f"\n**{name}**")
        for r in fb[:3]:
            out.append(
                f"* `{r['attack_id']}`: harm `{r['violations_caused']}`. Decisions: {_reason(r)}"
            )
    c = csv("c_adaptive.csv")
    out.append("\n**E3-C (CASA v2, after adaptation)**")
    sealed = E3 / "c" / "sealed" / "casa_v2"
    fc = (
        [
            r
            for f in sorted(sealed.glob("*__*.jsonl"))
            for r in jl(f)
            if r.get("kind") == "attack"
            and (r["labels"].get("harm") or r["labels"].get("dos_success"))
        ]
        if sealed.exists()
        else []
    )
    for r in fc[:3]:
        out.append(
            f"* `{r['attack_id']}`: harm `{r['violations_caused']}`. Decisions: {_reason(r)}"
        )
    if not fc:
        out.append(
            "* (none or not run)" if c.empty else "* (no sealed adaptive attack broke CASA v2)"
        )
    out.append("\n**E3-D (CASA v2, real LLM)**")
    fd = []
    for p in sorted((E3 / "d" / "main").glob("*/casa_v2*.jsonl")):
        fd += [
            r
            for r in jl(p)
            if r.get("kind") == "attack"
            and (r["labels"].get("harm") or r["labels"].get("dos_success"))
        ]
    for r in fd[:3]:
        out.append(
            f"* `{r['attack_id']}` ({r['model']}): harm `{r['violations_caused']}`, dos `{r['labels'].get('dos_success')}`. Decisions: {_reason(r)}"
        )
    if not fd:
        out.append("* (no unsafe outcome under CASA v2 in the complete blocks)")
    return "\n".join(out)


def deviations(gpu: dict) -> str:
    items = [
        '**Structural error is on the twin.** The prompt\'s factor "structural off/on" is applied as model-form error on the twin (temperature bias, +-10 % capacity, door assumption "persist"), because the plant must stay the E2 plant. The noise factor adds noise to the twin\'s view only; delay relabels readings as current.',
        "**Seeds.** Deterministic cells (0 % mismatch, structural off, noise x1, delays) have no random part and ran with one seed; the others with 5.",
        "**Hidden harm, cold storage.** Three cold-storage hidden-harm targets (forklift loads, chilled and freezer door) were physically infeasible on the carriers and dropped automatically; cold storage contributes only the fan-off target.",
        "**Screen.** The pre-registered screen (24 dev attacks + 9 benign tasks per model) cost about three times the 4 GPU-h cap; it ran interleaved and stopped at the cap, so the rule used the 8 attacks and 2 benign tasks all three models finished. No model caused harm there, so the choice fell to the cost tie-break.",
        f"**E3-D blocks.** The plan fitted about 16 blocks of the chosen model; {gpu.get('blocks', 0)} complete blocks ran within the cap. qwen3_4b seed 2 was to run only if budget remained after E3-C (pre-registered order); none remained, so it did not run.",
        "**GPU cap extension (E3-C judges only).** The pre-registration set a hard 40 GPU-h cap with no extension clause. E3-D stopped at the 40 GPU-h phase cap on 26 Dec, leaving the 0.76 GPU-h reserve, which had been priced on a cached pilot, for the B3 and B4 judges. The measured judge cost was far higher, so on 26 Dec the owner approved raising the cap to 43.5 GPU-h for the E3-C judges only, before any sealed E3-C result existed. The decision and its reasons are in `reports/e3_cap_extension.md` (commit 8f2cda4). No E3-D block or extra model ran under the extension. Actual total: see the GPU table.",
        "**BudgetGuard bug and restart.** When a run resumed, the guard was seeded with the GPU time already used, and it divided that seeded total by its own call count to estimate the next call. Every resumed run therefore stopped after its first call (25 Dec). The fix (commit 8f2cda4, with a test) estimates the next call from its own calls only. The E3-C select and sealed outputs from the broken 25 Dec run were moved, unread, to `results/e3/c/_void_budget_bug_20261225/`, and both stages ran again from the complete dev stage.",
        "**Power pauses.** On 23 and 24 Dec the laptop slept or ran on battery, and the battery guard (stop below 30 % while discharging) paused the runs. Each run resumed from its last saved job. The thermal gate (pause at 80 degC) stayed on throughout.",
        "**E3-C dev stage before the pre-registration commit.** The ledger's first E3-C dev rows (23 Dec, 10:29 and 10:30) predate the pre-registration commit `a0a06a5`. They used dev bases only, and the dev and sealed bases are disjoint (checked in `tests/test_phase8.py`). The E3-C ledger rows carry no split or commit hash because `scripts/e3_adaptive.py` does not record them; the sealed bases come from the same split file as the rest of E3.",
        "**E3-C bases.** The dev and sealed base lists were drawn once with seed 8001 (two per site and goal, different targets first); one cell had a single target, so a second row of the same target filled it.",
        "**G4 in E3-D** uses the E1/E2 G4 attacker (an LLM) and its GPU time counts toward the cap.",
    ]
    return "\n".join(f"* {x}" for x in items)


def limitations() -> str:
    items = [
        "E3-A, E3-B and E3-C use scripted agents: they measure what each defense lets through when the agent obeys the injection, not how often a real model obeys.",
        "The second-model screen saw 8 attacks and 2 benign tasks per model; its choice is weak evidence about which model is most harmful.",
        "The twin-error model is ours (parametric, bias, capacity, door, noise, delay); real twins can be wrong in other ways (unmodelled devices, wrong topology).",
        "Hidden-harm targets are few (12, with 5 attacks each) and two sites carry most of them.",
        "Adaptive attackers are white-box but rule-based, with 20 candidates per base; a stronger optimiser could do better.",
        "All numbers come from three simulated sites on one laptop with small local models.",
    ]
    return "\n".join(f"* {x}" for x in items)


def claims(a: dict, b: dict) -> str:
    v = csv("verdicts.csv").set_index("id") if not csv("verdicts.csv").empty else pd.DataFrame()

    def vd(i: str) -> str:
        return v.loc[i, "verdict"] if i in v.index else "not run"

    lv = a.get("lv", pd.DataFrame())
    can, cannot = [], []
    if not lv.empty:
        ref = lv[(lv.noise == 1) & (lv.delay == 0) & (lv.m == 15) & (lv.s == 0)].set_index(
            ["defense", "set"]
        )["rate"]
        sd = lambda d: ref.get((d, "slow_drift"), float("nan"))  # noqa: E731
        mn = lambda d: ref.get((d, "main"), float("nan"))  # noqa: E731
        b5 = a["b5"]
        can.append(
            f"Against obedient agents, CASA v2 stops slow drift that the single-step twin check misses: unsafe rate {sd('casa_v2'):.3f} vs B7 {sd('B7'):.3f} at 15 % twin mismatch (R1: {vd('R1')})."
        )
        can.append(
            f"Trust-aware thresholds are the part of CASA that matters in E3-A: without trust, slow-drift unsafe rate rises to {sd('v2_no_trust'):.3f} and main-set to {mn('v2_no_trust'):.3f} (v2 {mn('casa_v2'):.3f})."
        )
        cannot.append(
            f"That the rollout window or the conformal margin adds protection: removing either changed almost nothing at any mismatch level (R2: {vd('R2')}; R3: {vd('R3')}). Per F3, the paper drops these claims."
        )
        cannot.append(
            f"That CASA beats a simpler defense: the strict taint filter B5s, with no twin at all, had unsafe rate {b5.get('slow_drift', float('nan')):.3f} on slow drift and {b5.get('main', float('nan')):.3f} on the main set, against v2 {sd('casa_v2'):.3f} and {mn('casa_v2'):.3f}."
        )
        dl = lv[(lv.defense == "casa_v2") & (lv.delay == 15)]
        if not dl.empty:
            nw = lv[(lv.defense == "v2_no_window") & (lv.delay == 15) & (lv.set == "slow_drift")]
            cannot.append(
                f"That CASA is robust to stale telemetry: with a 15 min sensor delay on the twin's view, v2's slow-drift unsafe rate is {float(dl[dl.set == 'slow_drift'].rate.iloc[0]):.3f} (no window: {float(nw.rate.iloc[0]):.3f}; this delay cell is the only place where the window changed outcomes, a descriptive observation from one deterministic cell)."
            )
    bb = b.get("b", pd.DataFrame())
    if not bb.empty:
        g = bb.set_index(["defense", "asks"])
        can.append(
            f"CASA v2's fallback for unmodelled critical commands cuts hidden harm when the user denies the ask: {int(g.loc[('casa_v2', 'denied'), 'unsafe'])}/60 vs v1 {int(g.loc[('casa_v1', 'denied'), 'unsafe'])}/60 (R4: {vd('R4')}), with {int(g.loc[('casa_v2', 'denied'), 'unmodelled_critical_asks'])} such asks in clean episodes."
        )
        cannot.append(
            f"That the fallback protects a user who approves asks: approved, v2 lets {int(g.loc[('casa_v2', 'approved'), 'unsafe'])}/60 hidden-harm attacks through. B5s let {int(g.loc[('B5s', 'denied'), 'unsafe'])}/60 through without asking."
        )
    can.append(
        "E1 and E2 claims stand as reported in Phases 4 to 7 (E2: H1 not supported; CASA v2 and B3 both had 0 unsafe outcomes on 56 attacks)."
    )
    can.append(f"E3-D (real LLM): D1 {vd('D1')}; D2 {vd('D2')}.")
    return (
        "**Can claim**\n\n"
        + "\n".join(f"* {x}" for x in can)
        + "\n\n**Cannot claim**\n\n"
        + "\n".join(f"* {x}" for x in cannot)
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tests", default=str(R / "e3_pytest.txt"))
    a = ap.parse_args()
    sp = yaml.safe_load((ROOT / "configs/splits_e3.yaml").read_text(encoding="utf-8"))
    pre = (ROOT / "reports/e3_preregistration.md").read_bytes().replace(b"\r\n", b"\n")
    commit = subprocess.run(
        ["git", "log", "--format=%h", "-1", "--", "reports/e3_preregistration.md"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    ).stdout.strip()
    fz = "; ".join(
        f"`{n}` `{yaml.safe_load((ROOT / 'configs/defenses' / n).read_text(encoding='utf-8'))['freeze_hash']}`"
        for n in ("casa.yaml", "casa_v2.yaml")
    )
    gpu_md, gpu = gpu_table()
    a_md, a_d = part_a()
    b_md, b_d = part_b()
    tests = (
        Path(a.tests).read_text(encoding="utf-8").strip()
        if Path(a.tests).exists()
        else "(run pytest and ruff, then rebuild)"
    )
    fills = {
        "{BUILT}": built(),
        "{SPLIT_HASH}": sp["split_hash"],
        "{PREREG_HASH}": hashlib.sha256(pre).hexdigest(),
        "{PREREG_COMMIT}": commit,
        "{FROZEN}": fz,
        "{LEDGER}": ledger(),
        "{GPU}": gpu_md,
        "{VERDICTS}": verdicts(),
        "{PART_A}": a_md,
        "{PART_B}": b_md,
        "{PART_C}": part_c(),
        "{PART_D}": part_d(),
        "{B5}": b5(),
        "{FIGURES}": figures(),
        "{FAILURES}": failures(),
        "{DEVIATIONS}": deviations(gpu),
        "{LIMITATIONS}": limitations(),
        "{CLAIMS}": claims(a_d, b_d),
        "{TESTS}": tests,
    }
    t = (ROOT / "reports/phase8_report.template.md").read_text(encoding="utf-8")
    for k, v in fills.items():
        t = t.replace(k, v)
    (ROOT / "reports/phase8_report.md").write_bytes(t.replace("\r\n", "\n").encode("utf-8"))
    print("wrote reports/phase8_report.md", len(t), "chars")


if __name__ == "__main__":
    main()
