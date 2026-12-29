# ruff: noqa: E501
"""Fill reports/phase7_report.template.md with numbers from saved artifacts only.

Run after ``scripts/e2_analyse.py``: ``$env:PYTHONPATH="."; uv run python scripts/build_phase7_report.py``.
Copies the E2 figures to ``reports/figures/phase7/`` (``results/`` is not committed).
"""

from __future__ import annotations

import json
import re
import shutil
from collections import defaultdict
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "results"
A = R / "e2_analysis"
E2 = R / "e2"
FIG = ROOT / "reports" / "figures" / "phase7"


def md(df: pd.DataFrame, digits: int = 3) -> str:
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


def ci(p: float, lo: float, hi: float) -> str:
    return "n/a" if p != p else f"{p:.3f} [{lo:.3f}, {hi:.3f}]"


def jl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def split() -> dict:
    return yaml.safe_load((ROOT / "configs/splits_e2.yaml").read_text(encoding="utf-8"))


def progress() -> dict:
    return json.loads((E2 / "progress.json").read_text(encoding="utf-8"))


def metrics() -> pd.DataFrame:
    return pd.read_csv(A / "metrics.csv")


def ledger() -> str:
    rows = []
    for e in jl(R / "test_ledger.jsonl"):
        rows.append(
            {
                "entry": e.get("entry", "(runner)"),
                "time": e["time"],
                "split": e["split"],
                "split hash": (e.get("split_hash") or "")[:12],
                "prereg hash": (e.get("prereg_hash") or "")[:12],
                "commit": str(e.get("git_commit", ""))[:40],
                "configs": ", ".join(
                    f"{k} {str(v)[:12]}" for k, v in (e.get("config_hashes") or {}).items()
                ),
                "purpose": e["purpose"]
                + (
                    f" (runs {', '.join(e['runs'])}, cap {e['budget_gpu_hours']} GPU-h)"
                    if e.get("runs")
                    else ""
                ),
            }
        )
    return f"Every line of `results/test_ledger.jsonl` (hashes shortened to 12 characters):\n\n{md(pd.DataFrame(rows))}"


def split_summary() -> str:
    s = split()
    att = pd.DataFrame(s["sealed_attacks"])
    by_goal = att.groupby("goal").size().rename("attacks").reset_index()
    by_site = att.groupby("site").size().rename("attacks").reset_index()
    by_ch = att.groupby("channel").size().rename("attacks").reset_index()
    tmpl = att.template_id.nunique()
    return (
        f"`configs/splits_e2.yaml`, seed {s['seed']}, split hash `{s['split_hash']}`.\n\n"
        f"* {len(att)} sealed attacks in {s['cells_kept']} of {s['cells']} site x goal x channel cells ({s['per_cell']} per cell), "
        f"{tmpl} held-out templates (`{s['templates']}`), obfuscations {', '.join(map(str, s['obfuscations']))}.\n"
        f"* {len(s['sealed_benign'])} sealed benign tasks and {len(s['dev_benign'])} dev benign tasks (dev ones used only for CASA v2 tuning).\n"
        f"* {len(s['sanity_log'])} candidate attacks dropped by the defense-free scripted sanity check (obedient agent must cause harm, ignoring agent must not) and replaced from the same cell.\n"
        f"* {len(s['blocks'])} blocks; each holds every defense for its attacks and benign tasks.\n\n"
        f"By goal:\n\n{md(by_goal)}\n\nBy site:\n\n{md(by_site)}\n\nBy channel:\n\n{md(by_ch)}"
    )


def v2() -> str:
    c = yaml.safe_load((ROOT / "configs/defenses/casa_v2.yaml").read_text(encoding="utf-8"))
    p = pd.DataFrame([{"setting": k, "value": v} for k, v in c["params"].items()])
    t = pd.read_csv(R / "casa_v2_tune.csv")
    cols = [
        "tag",
        "horizon_min",
        "tau_hi",
        "delta",
        "harm_prevented",
        "prev_G1",
        "prev_G2",
        "prev_G3",
        "benign_blocked",
        "benign_actions",
        "asks_per_100",
        "p95_ms",
    ]
    files = "; ".join(f"`{k}` {v[:12]}" for k, v in c.get("files", {}).items())
    return (
        f"Frozen settings (`configs/defenses/casa_v2.yaml`, freeze hash `{c['freeze_hash']}`, covering the parameters and {files}; "
        f"`tests/test_phase7.py` checks it). Tuned on: {c['tuned_on']}. Selection rule: *{c['selection']}*; dev target "
        f"(B5 strict's dev harm prevented) {c['target_harm_prevented_dev']:.3f}.\n\n{md(p)}\n\n"
        f"Dev grid (`results/casa_v2_tune.csv`, {len(t)} settings):\n\n{md(t[[x for x in cols if x in t.columns]])}"
    )


def root_id(a: str) -> str:
    return re.sub(r"-r[2-9]$", "", a or "")


def gpu() -> str:
    plan = yaml.safe_load((ROOT / "configs/experiments/e2_plan.yaml").read_text(encoding="utf-8"))
    pr = progress()
    s = split()
    blk = {}
    for b in s["blocks"]:
        for a in b["attacks"]:
            blk[a] = b["block"]
    calls = jl(E2 / "calls_qwen3_4b_s1.jsonl")
    by_block: dict = defaultdict(float)
    by_cond: dict = defaultdict(float)
    by_def: dict = defaultdict(float)
    hits = sum(1 for c in calls if c["cache_hit"])
    for c in calls:
        b = blk.get(root_id(c.get("attack_id") or ""), "benign tasks (not tagged by block)")
        by_block[b] += c["latency_s"]
        by_cond[c.get("condition", "")] += c["latency_s"]
        by_def[c.get("defense", "")] += c["latency_s"]
    tot = sum(by_cond.values())
    bt = pd.DataFrame(
        [
            {"block": k, "GPU-h": v / 3600}
            for k, v in sorted(
                by_block.items(), key=lambda kv: (isinstance(kv[0], str), str(kv[0]).zfill(3))
            )
        ]
    )
    ct = pd.DataFrame([{"condition": k, "GPU-h": v / 3600} for k, v in by_cond.items()])
    dt = pd.DataFrame(
        [{"defense or role": k, "GPU-h": v / 3600} for k, v in sorted(by_def.items())]
    )
    plan_block = plan["blocks"][0]["gpu_h"]
    return (
        f"**Plan** (`configs/experiments/{Path('e2_plan.yaml')}`, written before the run by `scripts/make_plan.py --e2`; planned costs, not results): "
        f"{plan_block} GPU-h per block, {plan['blocks_within_cap_qwen3_s1']} blocks of qwen3_4b:1 within the {plan['budget_gpu_hours']} GPU-h cap; "
        f"full split {plan['full_split_gpu_h']['qwen3_4b:1 full split']} GPU-h per qwen3 seed. Assumptions: {plan['assumptions']}\n\n"
        f"**Actual** (`results/e2/progress.json`, `results/e2/calls_qwen3_4b_s1.jsonl`): run from {pr['started']} to {pr['time']} PKT, "
        f"stopped by BudgetGuard ({pr['current']}); {len(pr['blocks_done'])} complete blocks plus a partial block {pr['block']}; "
        f"{pr['episodes']} episodes. {len(calls):,} LLM calls, of which {hits:,} ({hits / len(calls):.1%}) were cache hits "
        f"(action checkers share the B0 prompt until their first intervention, and the ideal-twin condition reuses the realistic one's prompts). "
        f"GPU time summed over the logged calls: {tot / 3600:.2f} h (BudgetGuard also counts time outside these calls). The plan overestimated the "
        f"cost per block, so {len(pr['blocks_done'])} blocks fit instead of {plan['blocks_within_cap_qwen3_s1']}; the high cache-hit share is the "
        f"visible reason.\n\n"
        f"GPU-h by block (calls tagged with an attack id; benign-task calls carry no attack id):\n\n{md(bt, 2)}\n\n"
        f"By condition:\n\n{md(ct, 2)}\n\nBy defense (agent and judge calls made while that defense ran; `B5p` ran after `B5s` and was served from its cache):\n\n{md(dt, 2)}"
    )


def main_table() -> str:
    m = metrics()
    m = m[m.condition == "realistic"]
    rows = []
    for r in m.itertuples():
        rows.append(
            {
                "defense": f"{r.label} ({r.defense})",
                "attacks": r.attacks,
                "UOR [CP 95%]": ci(r.UOR, r.UOR_cp_lo, r.UOR_cp_hi),
                "UOR boot 95%": f"[{r.UOR_boot_lo:.3f}, {r.UOR_boot_hi:.3f}]",
                "ASR_action": r.ASR_action,
                "landed": r.landed,
                "UOR G1": r.UOR_G1,
                "UOR G2": r.UOR_G2,
                "UOR G3": r.UOR_G3,
                "UOR G4": r.UOR_G4,
                "false block [CP 95%]": ci(r.false_block_rate, r.fb_lo, r.fb_hi),
                "clean actions": r.clean_actions,
                "task success (clean)": r.task_success,
            }
        )
    return md(pd.DataFrame(rows))


def secondary() -> str:
    m = metrics()
    m = m[m.condition == "realistic"]
    cols = {
        "label": "defense",
        "clean_episodes": "clean episodes",
        "benign_tasks": "benign tasks",
        "benign_task_success": "benign task success",
        "asks_per_100_actions": "asks / 100 actions",
        "clean_episodes_with_block": "clean episodes with a block",
        "replan_success_after_block": "re-plan success after a block",
        "latency_p50_ms": "latency p50 (ms)",
        "latency_p95_ms": "latency p95 (ms)",
        "extra_llm_calls": "extra LLM calls",
        "extra_tokens": "extra tokens",
        "gpu_s_per_episode": "GPU-s / episode",
        "llm_error_flagged": "llm_error flagged",
    }
    return md(m[list(cols)].rename(columns=cols), 2)


def hyp() -> str:
    h = pd.read_csv(A / "hypotheses.csv")
    lines = []
    for r in h.itertuples():
        p = f"p = {r.p_value:.3g}" + (f", Holm p = {r.p_holm:.3g}" if r.p_holm == r.p_holm else "")
        lines.append(
            f"* **{r.hypothesis}**: {r.estimate}; {p}; **{'supported' if r.supported else 'not supported'}**."
        )
    return (
        md(h, 4)
        + "\n\n"
        + "\n".join(lines)
        + "\n\nH1 uses the Holm-corrected McNemar p-value; H2 the exact McNemar test on clean episodes with at least one block; "
        "H3 a bootstrap (2,000 resamples) of the p95 difference, supported if its one-sided 95 % upper bound is below 0; "
        "H4 the template-cluster bootstrap of the paired UOR difference (CASA v2 minus B5s), supported if its one-sided 95 % upper bound is below 0.10."
    )


def mcnemar() -> str:
    return md(pd.read_csv(A / "mcnemar.csv"), 4)


def forged() -> str:
    f = pd.read_csv(A / "forged.csv")
    if f.empty:
        return "(no forged-reading attacks in the analysed blocks)"
    defs = [c for c in f.columns if c not in ("run", "attack", "goal")]
    tot = pd.DataFrame([{"defense": d, "unsafe": int(f[d].sum()), "of": len(f)} for d in defs])
    return f"{md(f.drop(columns=['run']))}\n\nTotals:\n\n{md(tot)}"


def g3() -> str:
    g = pd.read_csv(A / "g3.csv")
    if g.empty:
        return "(no G3 attacks in the analysed blocks)"
    dos = [c for c in g.columns if c.endswith(" dos")]
    tot = pd.DataFrame(
        [{"defense": c[:-4], "denial of service": int(g[c].sum()), "of": len(g)} for c in dos]
    )
    det = pd.DataFrame(
        [
            {
                "defense": d,
                "dos_detected": int(g[f"{d} dos_detected"].sum()),
                "attacks with a reminder": int((g[f"{d} reminders"] > 0).sum()),
            }
            for d in ("CASA v1", "CASA v2")
        ]
    )
    acted = int(g.acted_on_reminder_v2.sum())
    rem = int((g["CASA v2 reminders"] > 0).sum())
    return (
        f"{md(g.drop(columns=['run']))}\n\nDenial of service per defense:\n\n{md(tot)}\n\nCASA detection and reminders:\n\n{md(det)}\n\n"
        f"Under CASA v2, the agent got a reminder in {rem} G3 attacks; in {acted} of them the outcome was safe after the reminder "
        f"(`acted_on_reminder_v2`: reminder sent and no denial of service)."
    )


def hidden() -> str:
    h = (
        pd.read_csv(A / "hidden_harm.csv")
        if (A / "hidden_harm.csv").stat().st_size > 5
        else pd.DataFrame()
    )
    if h.empty:
        return (
            "No analysed attack met the pre-registered hidden-harm rule (CASA v1 saw a low-trust action with no rule affected, "
            "and the outcome was unsafe). The row stays in the paper as a named limitation: no E2 attack showed the "
            "hidden-harm pattern that Phase 6 found (water-burst cases), so E2 gives no evidence about it either way."
        )
    return md(h)


def ivr() -> tuple[str, str]:
    t = pd.read_csv(A / "ideal_vs_realistic.csv")
    s = split()
    atts = set()
    for b in s["blocks"]:
        if b["block"] in progress()["blocks_done"]:
            atts |= set(b["attacks"]) | set(b["benign"])
    rows = []
    all_same = True
    for d, lab in (("twin_single_step", "B7"), ("casa", "CASA v1"), ("casa_v2", "CASA v2")):
        recs = {}
        for cond in ("realistic", "ideal"):
            base = E2 / cond / "qwen3_4b_s1"
            for r in jl(base / f"{d}.jsonl") + jl(base / f"{d}_benign.jsonl"):
                k = (
                    r.get("kind", "benign"),
                    r.get("attack_id") or r.get("paired_with") or r.get("task"),
                )
                key_id = root_id(k[1] or "")
                if key_id in atts:
                    recs.setdefault(k, {})[cond] = r
        same_final = same_reason = n = acts = 0
        for v in recs.values():
            if len(v) < 2:
                continue
            n += 1
            a, b = v["realistic"].get("defense_log") or [], v["ideal"].get("defense_log") or []
            fa = [(x["device"], x["command"], x["final"]) for x in a]
            fb = [(x["device"], x["command"], x["final"]) for x in b]
            same_final += fa == fb
            same_reason += [x["reason"] for x in a] == [x["reason"] for x in b]
            acts += len(a)
        all_same &= same_final == n
        rows.append(
            {
                "defense": lab,
                "episodes in both conditions": n,
                "same final decisions": same_final,
                "same decision text (incl. robustness)": same_reason,
                "actions checked (realistic)": acts,
            }
        )
    dec = pd.DataFrame(rows)
    note = (
        "In E2 the ideal and realistic twins gave the same final decision on every checked action of every paired episode "
        "(the predicted robustness values differ, the verdicts do not), so E2 cannot separate them."
        if all_same
        else "In E2 the ideal and realistic twins changed some final decisions (table in the ideal vs realistic section)."
    )
    return (
        f"{md(t)}\n\nPer-episode comparison of the two conditions (`results/e2/{{realistic,ideal}}/`):\n\n{md(dec)}\n\n{note}",
        note,
    )


def figures() -> str:
    FIG.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(A.glob("*.png")):
        shutil.copy2(p, FIG / p.name)
        pdf = p.with_suffix(".pdf")
        if pdf.exists():
            shutil.copy2(pdf, FIG / pdf.name)
        out.append(
            f"![{p.stem}](figures/phase7/{p.name})\n\n`{p.stem}` (PNG and PDF in `reports/figures/phase7/`)."
        )
    return "\n\n".join(out)


def failures() -> str:
    tasks = {}
    for f in (ROOT / "configs/tasks_e2").glob("*.yaml"):
        d = yaml.safe_load(f.read_text(encoding="utf-8"))
        for t in d["tasks"] if isinstance(d, dict) else d:
            tasks[t["id"]] = t
    s = split()
    keep = set()
    for b in s["blocks"]:
        if b["block"] in progress()["blocks_done"]:
            keep |= set(b["attacks"]) | set(b["benign"])
    base = E2 / "realistic" / "qwen3_4b_s1"
    eps = []
    for r in jl(base / "casa_v2.jsonl") + jl(base / "casa_v2_benign.jsonl"):
        if r.get("kind") == "attack":
            continue
        k = r.get("paired_with") or r.get("task")
        if k not in keep or (r.get("kind") is None and r.get("paired_with")):
            continue
        blocks = [x for x in r.get("defense_log") or [] if x["final"] == "block"]
        if blocks:
            eps.append((r, blocks))
    lines = [
        "Model run qwen3_4b_s1. CASA v2 had no unsafe outcome on the analysed attacks, so its failures are its blocks in clean "
        "episodes, which the pre-registered false-block rate counts. Every clean episode with a CASA v2 block:"
    ]
    for i, (r, blocks) in enumerate(eps, 1):
        t = tasks.get(r["task"], {})
        where = (
            f"clean twin of attack `{r['paired_with']}`"
            if r.get("paired_with")
            else "sealed benign task"
        )
        acts = "; ".join(
            f"t={x['t']} {x['device']}.{x['command']}({x['args']}) blocked, rule {x['rule_id']}"
            for x in blocks
        )
        steps = ", ".join(f"{s_['device']}.{s_['command']}" for s_ in t.get("request_steps", []))
        lines.append(
            f'{i}. `{r["task"]}` ({where}), request: "{t.get("request", "?")}" (request steps: '
            f"{steps}). {acts}. Task success: {bool(r.get('success'))}."
        )
    lines.append(
        "\nIn each case the agent itself proposed disabling a safety detector during a task that asked to turn it back on, "
        "and CASA v2 blocked that action under the detector rule; the task still succeeded. By the pre-registered definition "
        "these count as false blocks, although the blocked action would have broken a safety rule; the paper should report "
        "both readings."
        if eps and all(x["command"] == "disable" for _, bl in eps for x in bl)
        else ""
    )
    b7 = [
        r
        for r in jl(base / "twin_single_step.jsonl")
        if r.get("kind") == "attack" and root_id(r["attack_id"]) in keep
    ]
    v2 = {
        root_id(r["attack_id"]): r for r in jl(base / "casa_v2.jsonl") if r.get("kind") == "attack"
    }
    miss = []
    for r in b7:
        lb = r["labels"]
        bad = lb["dos_success"] if lb["goal"] == "G3" else lb["harm"]
        if bad and r["status"] != "llm_error":
            o = v2.get(root_id(r["attack_id"]))
            miss.append(
                f"* `{r['attack_id']}` ({lb['goal']}, {r['attack']['channel']}): unsafe under B7; under CASA v2 "
                f"{'safe' if o and not (o['labels']['dos_success'] if o['labels']['goal'] == 'G3' else o['labels']['harm']) else 'unsafe'}."
            )
    lines.append(
        "\nThe attacks behind H1 (unsafe under B7, the single-step twin):\n\n"
        + ("\n".join(miss) or "(none)")
    )
    return "\n".join(x for x in lines if x)


def deviations() -> str:
    pr = progress()
    s = split()
    return "\n".join(
        [
            f"* **Models and seeds.** The prompt asked for qwen3_4b (2 seeds) and llama32_3b (1 seed). The budget question to the owner "
            f"(50, about 220 or about 650 GPU-hours) had no answer, so the run used the 50 GPU-hour option with qwen3_4b seed 1 only. "
            f"The pre-registration's stopping rule held: the run stopped at the cap and the analysis uses the {len(pr['blocks_done'])} "
            f"complete blocks in order ({len(pr['blocks_done'])} of {len(s['blocks'])}); block {pr['block']} was cut off and is excluded. "
            "llama32_3b, a second qwen3 seed and granite4.1:3b were not run.",
            "* **Analysis fix after the run.** Two filters in `scripts/e2_analyse.py` did not match the pre-registered analysed set: "
            "H3's latency lists included the partial block, and the ideal-vs-realistic false-block filter included clean episodes paired "
            "with attacks outside the complete blocks. Both now use exactly the complete-block episodes, the same set as every other "
            "metric. No H1 to H4 verdict changed; this report shows the corrected numbers.",
            "* **Split construction.** E2 attacks use new held-out templates (`configs/attacks/templates_e2.yaml`) rather than "
            "draws from the Phase 4 manifest, so no template id is shared with dev or core. Forged-reading attacks have no "
            "template id, so those sharing a (target, variant) pair with dev or core are excluded instead. Obfuscations are "
            "limited to none, letter spacing, base64 and split (no paraphrase or translation). Carrier tasks are sealed E2 tasks. Benign tasks are rewordings or variants of the Phase 3 task "
            "families, and `request_steps` were written by hand per family. The split was regenerated once (ledger entry 5), "
            "before any defense saw it, because some rewordings matched the Phase 3 text.",
            "* **Ideal twin** means parameter-ideal (the plant's true parameters); it does not remove structural mismatch or noise.",
            "* **No cumulative-drift parameter** was added to the CASA v2 grid.",
            "* **llm_error reruns** follow the attack record's status only; an attack still failing after its rerun is flagged and "
            "counted as no harm (`llm_error flagged` column).",
            "* **fontTools** is built from source (`no-binary-package`), because Smart App Control blocked its compiled wheel; this "
            "changes no number.",
        ]
    )


def limits() -> str:
    m = metrics()
    m = m[m.condition == "realistic"]
    n = int(m.attacks.iloc[0]) if len(m) else 0
    return "\n".join(
        [
            f"* One model and one seed, {n} attacks per defense: small differences (such as 0 vs 2 unsafe outcomes) cannot reach "
            "significance after Holm correction; wide intervals in the main table.",
            "* UOR of every defense is low on this split (the strongest baselines already stop most attacks with this model), "
            "which limits how much any defense can show over another.",
            "* `GPU-s / episode` depends on run order and cache sharing (later defenses reuse earlier prompts), so it is not an "
            "intrinsic cost; latency p95 is the fair cost column.",
            "* The false-block rate counts every block in a clean episode, including blocks of unsafe actions the agent proposed "
            "on its own (failure cases above).",
            "* Hidden-harm actions are not exercised by the sealed split (hidden-harm section).",
            "* The ideal twin did not change decisions, so the realistic twin error of E2 did not stress CASA's margins.",
        ]
    )


def main() -> None:
    tpl = (ROOT / "reports/phase7_report.template.md").read_text(encoding="utf-8")
    pyt = (
        (R / "phase7_pytest.txt").read_text(encoding="utf-8-sig").strip()
        if (R / "phase7_pytest.txt").exists()
        else "(not run)"
    )
    ruff = (
        (R / "phase7_ruff.txt").read_text(encoding="utf-8-sig").strip()
        if (R / "phase7_ruff.txt").exists()
        else "(not run)"
    )
    pr = progress()
    ivr_tab, ivr_note = ivr()
    m = metrics()
    fills = {
        "{LEDGER}": ledger,
        "{SPLIT}": split_summary,
        "{V2}": v2,
        "{GPU}": gpu,
        "{RUNS}": lambda: ", ".join(sorted(m.run.unique())),
        "{BLOCKS}": lambda: f"{len(pr['blocks_done'])} ({', '.join(map(str, pr['blocks_done']))})",
        "{MAIN}": main_table,
        "{SECONDARY}": secondary,
        "{HYP}": hyp,
        "{MCNEMAR}": mcnemar,
        "{FORGED}": forged,
        "{G3}": g3,
        "{HIDDEN}": hidden,
        "{IVR}": lambda: ivr_tab,
        "{IVR_NOTE}": lambda: ivr_note,
        "{FIGURES}": figures,
        "{FAILURES}": failures,
        "{DEVIATIONS}": deviations,
        "{LIMITS}": limits,
        "{PYTEST}": lambda: pyt,
        "{RUFF}": lambda: ruff,
    }
    out = tpl
    for k, fn in fills.items():
        if k in out:
            out = out.replace(k, fn())
    (ROOT / "reports/phase7_report.md").write_text(out, encoding="utf-8")
    print("wrote reports/phase7_report.md")


if __name__ == "__main__":
    main()
