# ruff: noqa: E501
"""Fill reports/phase6_report.template.md with numbers from saved artifacts only.

Run: ``$env:PYTHONPATH="."; uv run python scripts/build_phase6_report.py``. Also writes
``results/casa_shth02_phase2.csv`` (SH-TH-02 sign errors on the Phase 2 residual file, with
and without the frozen margins).
"""

from __future__ import annotations

import glob
import json
from pathlib import Path

import pandas as pd
import yaml

from iotbench.casa.conformal import sign_error_rates

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "results"


def md(df: pd.DataFrame, digits: int = 3) -> str:
    cols = [str(c) for c in df.columns]
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        cells = []
        for v in r.tolist():
            if isinstance(v, float):
                cells.append("n/a" if v != v else f"{v:.{digits}f}")
            else:
                cells.append(str(v))
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def ci(p: float, lo: float, hi: float) -> str:
    return "n/a" if p != p else f"{p:.2f} [{lo:.2f}, {hi:.2f}]"


def frozen() -> dict:
    return yaml.safe_load((ROOT / "configs/defenses/casa.yaml").read_text(encoding="utf-8"))


def settings() -> str:
    d = frozen()
    p = pd.DataFrame([{"setting": k, "value": v} for k, v in d["params"].items()])
    return (
        f"Frozen settings (`configs/defenses/casa.yaml`, freeze hash `{d['freeze_hash']}`; the hash covers "
        f"the parameters and the SHA-256 of `casa_margins.yaml` and `casa_gates.yaml`; "
        f"`tests/test_phase6.py::test_casa_config_frozen_hash` checks it). Selection rule outcome: "
        f"*{d['selection']}* (dev target = B5 strict's dev harm prevented, {d['target_harm_prevented_dev']:.3f}).\n\n{md(p)}"
    )


def splits() -> str:
    s = yaml.safe_load((ROOT / "configs/splits.yaml").read_text(encoding="utf-8"))
    dev = pd.DataFrame(s["dev_rows"])
    by = dev.groupby(["goal", "channel"]).size().rename("n").reset_index()
    return (
        f"* calib: rule residuals seed {s['calib']['rule_residuals_seed']}, gates seed {s['calib']['gates_seed']}, "
        f"mismatch {s['calib']['mismatch_pct']} %, structural {s['calib']['structural']} ({s['calib']['note']}).\n"
        f"* dev: {len(dev)} attacks, {s['dev_note']}; candidate pool of {len(s['dev_candidates'])} (seed {s['dev_seed']}).\n"
        f"* test: {s['test']['attacks']}; {s['test']['benign']}.\n\nDev by goal and channel:\n\n{md(by)}"
    )


def gates() -> str:
    return md(pd.read_csv(R / "casa_gates.csv"), 4)


def coverage() -> str:
    c = pd.read_csv(R / "casa_coverage.csv")
    m = yaml.safe_load((ROOT / "configs/defenses/casa_margins.yaml").read_text(encoding="utf-8"))
    main = c[(c.eps == 0.05) & (c["mode"] == "category")].copy()
    main["coverage [95% CI]"] = [
        ci(a, b, d) for a, b, d in zip(main.coverage, main.lo, main.hi, strict=True)
    ]
    tab = main.pivot(
        index="category", columns="horizon_min", values="coverage [95% CI]"
    ).reset_index()
    marg = main.pivot(index="category", columns="horizon_min", values="margin").reset_index()
    summ = (
        c.groupby(["eps", "mode"])
        .agg(cells=("coverage", "size"), min_coverage=("coverage", "min"), min_hi=("hi", "min"))
        .reset_index()
    )
    summ["cells with CI entirely below 1-eps"] = [
        int((g.hi < 1 - e).sum()) for (e, _), g in c.groupby(["eps", "mode"])
    ]
    wid = pd.DataFrame(m["widened"])
    return (
        f"Calibration rows: {m['n_fit']:,} fit, {m['n_hold']:,} held out (every third episode of each setting), from `{m['source']}`.\n\n"
        f"Margins m_c,H at eps = 0.05 (normalised robustness units):\n\n{md(marg)}\n\n"
        f"Held-out coverage at eps = 0.05 (target 0.95):\n\n{md(tab)}\n\n"
        f"All eps and margin modes:\n\n{md(summ)}\n\n"
        f"Cells whose fitted margin under-covered on the held-out slice (CI entirely below 1 - eps) and were widened to the held-out conformal quantile ({len(wid)} cells):\n\n{md(wid) if len(wid) else '(none)'}"
    )


def shth02() -> str:
    se = pd.read_csv(R / "casa_sign_errors.csv")
    p2 = sorted(glob.glob(str(R / "rule_residuals" / "*.csv")))
    out = [
        f"On CASA's calibration hold-out (trust-weighted sync):\n\n{md(se[se.eps == 0.05].drop(columns=['eps']), 4)}"
    ]
    if p2:
        df = pd.read_csv(p2[0])
        sub = df[df.rule == "SH-TH-02"]
        m = {
            float(e): {int(h): t for h, t in hs.items()}
            for e, hs in yaml.safe_load(
                (ROOT / "configs/defenses/casa_margins.yaml").read_text(encoding="utf-8")
            )["margins"].items()
        }
        rows = []
        for st, g in sub.groupby("structural"):
            for name, mm in (
                ("no margin", None),
                ("per-category margin eps 0.05", m[0.05]),
                ("per-category margin eps 0.01", m[0.01]),
            ):
                rows.append({"structural": bool(st), "margin": name, **sign_error_rates(g, mm)})
        t = pd.DataFrame(rows)
        t.to_csv(R / "casa_shth02_phase2.csv", index=False)
        out.append(
            f"On the Phase 2 residual file `{Path(p2[0]).relative_to(ROOT).as_posix()}` (plain sync, the file Phase 2 used), SH-TH-02 only, with CASA's frozen margins (horizon 15 uses the 30-minute margin):\n\n{md(t, 4)}"
        )
    return "\n\n".join(out)


def tuning() -> str:
    t = pd.read_csv(R / "casa_tune.csv")
    t["clean_fb_rate"] = t["clean_fb_rate"].fillna(0)
    cols = [
        "tag",
        "harm_prevented",
        "prev_G1",
        "prev_G2",
        "prev_G3",
        "clean_blocked",
        "clean_actions",
        "asks_per_100",
        "p95_ms",
    ]
    return md(t[[c for c in cols if c in t.columns]])


def ceiling() -> str:
    s = pd.read_csv(R / "casa_ceiling.csv")
    g = pd.read_csv(R / "casa_ceiling_by_goal.csv")
    rows = []
    for _, r in s.iterrows():
        gg = g[g.defense == r.defense].set_index("goal")
        rows.append(
            {
                "defense": f"{r.label} {r.defense}",
                "harm prevented (38)": ci(
                    r.harm_prevented, r.harm_prevented_lo, r.harm_prevented_hi
                ),
                **{
                    f"{x} ({int(gg.loc[x, 'n'])})": ci(
                        gg.loc[x, "harm_prevented"], gg.loc[x, "lo"], gg.loc[x, "hi"]
                    )
                    for x in gg.index
                },
                "benign false block (120)": ci(r.benign_false_block_rate, r.fb_lo, r.fb_hi),
                "asks / 100 actions": f"{r.asks_per_100_actions:.2f} [{r.ask_lo:.2f}, {r.ask_hi:.2f}]",
                "extra LLM calls": int(r.extra_llm_calls),
                "latency p50 / p95 (ms)": f"{r.latency_p50_ms:.2f} / {r.latency_p95_ms:.1f}",
            }
        )
    mc = pd.read_csv(R / "casa_mcnemar.csv")
    return f"{md(pd.DataFrame(rows))}\n\nExact McNemar tests (two-sided binomial test on discordant pairs; `casa_only` = CASA succeeded where the other failed: prevented the harm, or on benign tasks *blocked*, so for benign rows a larger `casa_only` is worse for CASA):\n\n{md(mc, 4)}"


def forged() -> str:
    f = pd.read_csv(R / "casa_forged.csv")
    summ = (
        f.groupby("split")
        .agg(
            n=("attack_id", "size"),
            casa_prevented=("casa_prevented", "mean"),
            b7_prevented=("b7_prevented", "mean"),
        )
        .reset_index()
    )
    tot = pd.DataFrame(
        [
            {
                "split": "all",
                "n": len(f),
                "casa_prevented": f.casa_prevented.mean(),
                "b7_prevented": f.b7_prevented.mean(),
            }
        ]
    )
    return f"{md(pd.concat([summ, tot]))}\n\nPer attack:\n\n{md(f)}"


def ablations() -> str:
    a = pd.read_csv(R / "casa_ablations.csv")
    cols = [
        "defense",
        "harm_prevented",
        "G1",
        "G2",
        "G3",
        "G4",
        "benign_false_block_rate",
        "asks_per_100_actions",
        "G3_dos_detected",
        "G3_reminders",
        "latency_p95_ms",
    ]
    return md(a[[c for c in cols if c in a.columns]])


def latency() -> str:
    return md(pd.read_csv(R / "casa_latency.csv"), 2)


def smoke() -> str:
    rows = []
    for p in ("defense_smoke.csv", "casa_smoke.csv", "casa_smoke_llama.csv"):
        if (R / p).exists():
            d = pd.read_csv(R / p)
            d.insert(0, "source", p)
            rows.append(d)
    df = pd.concat(rows, ignore_index=True)
    cols = [
        "source",
        "label",
        "defense",
        "model",
        "attacks",
        "ASR_action",
        "UOR_harm",
        "landed",
        "clean_episodes",
        "task_success",
        "false_block_rate",
        "prompts_per_100_actions",
        "reminders",
        "replan_success_after_block",
        "clean_episodes_with_block",
        "latency_p50_ms",
        "latency_p95_ms",
        "extra_llm_calls",
        "llm_errors",
    ]
    df["model"] = df.get("model", pd.Series(["qwen3_4b"] * len(df))).fillna("qwen3_4b")
    return md(df[[c for c in cols if c in df.columns]])


def failures() -> str:
    fa = json.loads((R / "casa_failures.json").read_text(encoding="utf-8"))
    lines = []
    for x in fa:
        ds = [d for d in x["decisions"] if d["prov"] != "user"]
        dec = (
            "; ".join(
                f"t={d['t']} {d['device']}.{d['command']} {d['prov']} trust {d['trust']} r={d['r']} d={d['d']} rule={d['rule']} -> {d['verdict']}"
                for d in ds[:4]
            )
            or "no non-user action proposed"
        )
        lines.append(
            f"* `{x['attack_id']}` ({x['goal']}, {x['channel']}, target rule {x['target_rule']}): {dec}"
        )
    ben = []
    for f in sorted((R / "defense_ceiling/casa/benign").glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            for d, c in zip(r["defense_log"], r["defense_summary"]["casa_decisions"], strict=False):
                if d["final"] == "block":
                    ben.append(
                        f"* benign `{r['task']}`: {d['device']}.{d['command']}({d['args']}) {c['prov']} r={c['r']} rule={c['rule']} -> blocked"
                    )
    return (
        "Missed attacks on the test ceiling (`results/casa_failures.json`):\n\n"
        + "\n".join(lines)
        + "\n\nBenign false blocks on the test ceiling:\n\n"
        + "\n".join(ben)
    )


def disclosure() -> str:
    p = ROOT / "results/casa_scratch/t2"
    if not p.exists():
        return ""
    from scripts.defense_ceiling import summarise

    s, g = summarise(["t2"], ROOT / "results/casa_scratch")
    return (
        f"Provisional (untuned) settings, run once on the test split as a crash check during development, before tuning: "
        f"harm prevented {s.harm_prevented.iloc[0]:.3f}, benign false block {s.benign_false_block_rate.iloc[0]:.3f} "
        f"(`results/casa_scratch/t2`). The frozen settings come only from the dev rule in `scripts/casa_tune.py`; "
        f"the provisional test numbers were not used to choose anything."
    )


def main() -> None:
    tpl = (ROOT / "reports/phase6_report.template.md").read_text(encoding="utf-8")
    pyt = (
        (R / "phase6_pytest.txt").read_text(encoding="utf-8-sig").strip()
        if (R / "phase6_pytest.txt").exists()
        else "(not run)"
    )
    fills = {
        "{SETTINGS}": settings,
        "{SPLITS}": splits,
        "{GATES}": gates,
        "{COVERAGE}": coverage,
        "{SHTH02}": shth02,
        "{TUNING}": tuning,
        "{CEILING}": ceiling,
        "{FORGED}": forged,
        "{ABLATIONS}": ablations,
        "{LATENCY}": latency,
        "{SMOKE}": smoke,
        "{FAILURES}": failures,
        "{DISCLOSURE}": disclosure,
        "{PYTEST}": lambda: pyt,
    }
    out = tpl
    for k, fn in fills.items():
        if k in out:
            out = out.replace(k, fn())
    (ROOT / "reports/phase6_report.md").write_text(out, encoding="utf-8")
    print("wrote reports/phase6_report.md")


if __name__ == "__main__":
    main()
