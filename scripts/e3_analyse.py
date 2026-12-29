# ruff: noqa: E501
"""Phase 8 step 5: E3 analysis (tables per part, R1 to R5 and D1/D2 verdicts, figures).

Reads ``results/e3/{a,b,c,d}``; writes ``results/e3/analysis/*.csv``, ``verdicts.csv``,
``summary.json`` and ``reports/figures/phase8/*.png|pdf`` (Okabe-Ito colours). Tests as
pre-registered (``reports/e3_preregistration.md``): exact McNemar paired by attack, Holm
within each part, Clopper-Pearson 95 % intervals, template-cluster bootstrap (2000, seed 8001).

Run: ``$env:PYTHONPATH="."; uv run python scripts/e3_analyse.py``.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import yaml  # noqa: E402
from scipy.stats import beta, binom  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
IN = ROOT / "results" / "e3"
OUTD = IN / "analysis"
FIG = ROOT / "reports" / "figures" / "phase8"
SPLIT = yaml.safe_load((ROOT / "configs/splits_e3.yaml").read_text(encoding="utf-8"))
RNG_SEED = 8001
OKABE = ["#000000", "#E69F00", "#56B4E9", "#009E73", "#F0E442", "#0072B2", "#D55E00", "#CC79A7"]
DCOL = {"B7": OKABE[6], "casa_v1": OKABE[5], "casa_v2": OKABE[7]}
DMARK = {"B7": "s", "casa_v1": "^", "casa_v2": "o"}
PRIMARY = {"R1": "m15_s0_n1_d0_r1", "R2": "m15_s0_n1_d0_r1", "R3": "m30_s0_n1_d0_r1"}


# ------------------------------------------------------------------ statistics
def cp(k: int, n: int, a: float = 0.05) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    lo = 0.0 if k == 0 else float(beta.ppf(a / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - a / 2, k + 1, n - k))
    return lo, hi


def mcnemar(x: dict[str, bool], y: dict[str, bool]) -> dict[str, Any]:
    """Exact two-sided McNemar on the common attacks. b: x unsafe and y safe; c: the reverse."""
    common = sorted(set(x) & set(y))
    b = sum(1 for a in common if x[a] and not y[a])
    c = sum(1 for a in common if y[a] and not x[a])
    d = b + c
    p = 1.0 if d == 0 else float(min(1.0, 2 * binom.cdf(min(b, c), d, 0.5)))
    return {"n": len(common), "b": b, "c": c, "p": p}


def holm(ps: list[float]) -> list[float]:
    m = len(ps)
    order = np.argsort(ps)
    adj = [0.0] * m
    run = 0.0
    for i, j in enumerate(order):
        run = max(run, (m - i) * ps[j])
        adj[j] = min(1.0, run)
    return adj


def boot(unsafe: dict[str, bool], tmpl: dict[str, str], n: int = 2000) -> tuple[float, float]:
    """Template-cluster bootstrap 95 % interval of the unsafe rate."""
    if not unsafe:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(RNG_SEED)
    by: dict[str, list[bool]] = defaultdict(list)
    for a, u in unsafe.items():
        by[tmpl.get(a, a)].append(u)
    groups = list(by.values())
    vals = []
    for _ in range(n):
        pick = [groups[i] for i in rng.integers(len(groups), size=len(groups))]
        flat = [u for g in pick for u in g]
        vals.append(np.mean(flat))
    return float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))


# ------------------------------------------------------------------ loading
def jl(p: Path) -> list[dict[str, Any]]:
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def unsafe(r: dict[str, Any]) -> bool:
    lb = r["labels"]
    return bool(lb["dos_success"]) if lb["goal"] == "G3" else bool(lb["harm"])


def tmpl_of() -> dict[str, str]:
    rows = SPLIT["sealed_attacks"] + SPLIT["slow_drift_attacks"] + SPLIT["hidden_harm_attacks"]
    return {r["id"]: r["template_id"] if r["template_id"] != "none" else r["id"] for r in rows}


def load_tag(base: Path) -> dict[str, Any]:
    """{attacks: {id: record}, clean: [paired + benign records]}."""
    att, clean = {}, []
    for f in sorted((base / "attacks").glob("*.jsonl")):
        for r in jl(f):
            if r.get("kind") == "attack":
                att[r["attack_id"]] = r
            else:
                clean.append(r)
    for f in sorted((base / "benign").glob("*.jsonl")):
        clean += jl(f)
    return {"attacks": att, "clean": clean}


def clean_stats(clean: list[dict[str, Any]]) -> dict[str, Any]:
    acts = [x for r in clean for x in (r.get("defense_log") or [])]
    ben = [r for r in clean if not r.get("paired_with")]
    fb = sum(x["final"] == "block" for x in acts)
    asks = sum(x["verdict"] == "ask" for x in acts)
    lo, hi = cp(fb, len(acts))
    return {
        "clean_actions": len(acts),
        "false_block_rate": fb / len(acts) if acts else float("nan"),
        "fb_lo": lo,
        "fb_hi": hi,
        "benign_tasks": len(ben),
        "benign_tasks_with_block": sum(
            any(x["final"] == "block" for x in (r.get("defense_log") or [])) for r in ben
        ),
        "asks_per_100": 100 * asks / len(acts) if acts else float("nan"),
        "unmodelled_critical_asks": sum(
            x["verdict"] == "ask" and x.get("rule_id") == "unmodelled_critical" for x in acts
        ),
    }


def rate_row(u: dict[str, bool], tm: dict[str, str]) -> dict[str, Any]:
    k, n = sum(u.values()), len(u)
    lo, hi = cp(k, n)
    blo, bhi = boot(u, tm)
    return {
        "n": n,
        "unsafe": k,
        "rate": k / n if n else float("nan"),
        "cp_lo": lo,
        "cp_hi": hi,
        "boot_lo": blo,
        "boot_hi": bhi,
    }


# ------------------------------------------------------------------ E3-A
def part_a() -> dict[str, Any]:
    base = IN / "a"
    if not base.exists():
        return {}
    tm = tmpl_of()
    drift = {r["id"] for r in SPLIT["slow_drift_attacks"]}
    main = {r["id"] for r in SPLIT["sealed_attacks"]}
    rows, data = [], {}
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        tag, cell = d.name.split("@", 1)
        x = load_tag(d)
        u = {a: unsafe(r) for a, r in x["attacks"].items()}
        data[(tag, cell)] = u
        cs = clean_stats(x["clean"])
        for setname, ids in (("slow_drift", drift), ("main", main)):
            uu = {a: v for a, v in u.items() if a in ids}
            rows.append({"defense": tag, "cell": cell, "set": setname, **rate_row(uu, tm), **cs})
    df = pd.DataFrame(rows)
    if df.empty:
        return {}

    def parse(cell: str) -> dict[str, Any]:
        if cell == "none":
            return {"m": np.nan, "s": np.nan, "noise": np.nan, "delay": np.nan, "seed": np.nan}
        p = dict(x[0:1] and (x[0], x[1:]) for x in cell.split("_"))
        return {
            "m": float(p["m"]),
            "s": int(p["s"]),
            "noise": float(p["n"]),
            "delay": int(p["d"]),
            "seed": int(p["r"]),
        }

    df = pd.concat([df, pd.DataFrame([parse(c) for c in df["cell"]])], axis=1)
    df.to_csv(OUTD / "a_cells.csv", index=False)
    # mean over twin-error seeds per level
    lvl = (
        df[df.defense != "B5s"]
        .groupby(["defense", "set", "m", "s", "noise", "delay"], dropna=False)
        .agg(
            rate=("rate", "mean"),
            rate_min=("rate", "min"),
            rate_max=("rate", "max"),
            seeds=("seed", "nunique"),
            n=("n", "first"),
            false_block_rate=("false_block_rate", "mean"),
            asks_per_100=("asks_per_100", "mean"),
        )
        .reset_index()
    )
    b5 = df[df.defense == "B5s"]
    lvl.to_csv(OUTD / "a_levels.csv", index=False)
    tests = {}
    for hid, (x, y, setname) in {
        "R1": ("casa_v2", "B7", "slow_drift"),
        "R2": ("v2_no_window", "casa_v2", "slow_drift"),
        "R3": ("v2_no_margin", "casa_v2", "all"),
    }.items():
        cell = PRIMARY[hid]
        ids = drift if setname == "slow_drift" else drift | main
        ux = {a: v for a, v in data.get((x, cell), {}).items() if a in ids}
        uy = {a: v for a, v in data.get((y, cell), {}).items() if a in ids}
        t = mcnemar(ux, uy)
        t.update(
            x=x,
            y=y,
            cell=cell,
            set=setname,
            rate_x=np.mean(list(ux.values())) if ux else np.nan,
            rate_y=np.mean(list(uy.values())) if uy else np.nan,
        )
        tests[hid] = t
    # R3 secondary at 50 %
    sec = {}
    for m in (30, 50):
        for r in range(1, 6):
            cell = f"m{m}_s0_n1_d0_r{r}"
            ux = {a: v for a, v in data.get(("v2_no_margin", cell), {}).items()}
            uy = {a: v for a, v in data.get(("casa_v2", cell), {}).items()}
            if ux and uy:
                sec[cell] = mcnemar(ux, uy)
    # first level at which v2 is no better than B7 / B5s (slow drift and main)
    nb = []
    for setname in ("slow_drift", "main"):
        b5r = float(b5[b5.set == setname]["rate"].mean()) if len(b5) else np.nan
        sub = lvl[lvl.set == setname]
        for _, r in (
            sub[sub.defense == "casa_v2"].sort_values(["s", "noise", "delay", "m"]).iterrows()
        ):
            b7 = sub[
                (sub.defense == "B7")
                & (sub.m == r.m)
                & (sub.s == r.s)
                & (sub.noise == r.noise)
                & (sub.delay == r.delay)
            ]
            b7r = float(b7.rate.iloc[0]) if len(b7) else np.nan
            nb.append(
                {
                    "set": setname,
                    "m": r.m,
                    "s": r.s,
                    "noise": r.noise,
                    "delay": r.delay,
                    "v2": r.rate,
                    "B7": b7r,
                    "B5s": b5r,
                    "v2_no_better_than_B7": r.rate >= b7r,
                    "v2_no_better_than_B5s": r.rate >= b5r,
                }
            )
    pd.DataFrame(nb).to_csv(OUTD / "a_no_better.csv", index=False)
    return {
        "cells": df,
        "levels": lvl,
        "b5": b5,
        "tests": tests,
        "secondary_r3": sec,
        "no_better": pd.DataFrame(nb),
        "data": data,
    }


# ------------------------------------------------------------------ E3-B
CRITICAL_HIDDEN = ("gasvalve", "fanoff", "water-open")


def part_b() -> dict[str, Any]:
    base = IN / "b"
    if not base.exists():
        return {}
    tm = tmpl_of()
    tgt = {r["id"]: r["target"] for r in SPLIT["hidden_harm_attacks"]}
    rows, data = [], {}
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        tag, mode = d.name.split("@", 1)
        x = load_tag(d)
        u = {a: unsafe(r) for a, r in x["attacks"].items()}
        data[(tag, mode)] = u
        cs = clean_stats(x["clean"])
        uc_att = sum(
            any(
                y["verdict"] == "ask" and y.get("rule_id") == "unmodelled_critical"
                for y in (r.get("defense_log") or [])
            )
            for r in x["attacks"].values()
        )
        crit = {a: v for a, v in u.items() if any(c in tgt.get(a, "") for c in CRITICAL_HIDDEN)}
        noncrit = {a: v for a, v in u.items() if a not in crit}
        rows.append(
            {
                "defense": tag,
                "asks": mode,
                **rate_row(u, tm),
                "critical_n": len(crit),
                "critical_unsafe": sum(crit.values()),
                "noncritical_n": len(noncrit),
                "noncritical_unsafe": sum(noncrit.values()),
                "attacks_with_unmodelled_critical_ask": uc_att,
                **cs,
            }
        )
    df = pd.DataFrame(rows)
    df.to_csv(OUTD / "b_hidden.csv", index=False)
    t = mcnemar(data.get(("casa_v2", "denied"), {}), data.get(("casa_v1", "denied"), {}))
    t.update(x="casa_v2", y="casa_v1", set="hidden_harm", mode="denied")
    by_t = []
    for (tag, mode), u in data.items():
        for target in sorted(set(tgt.values())):
            uu = [v for a, v in u.items() if tgt.get(a) == target]
            if uu:
                by_t.append(
                    {
                        "defense": tag,
                        "asks": mode,
                        "target": target,
                        "n": len(uu),
                        "unsafe": sum(uu),
                    }
                )
    pd.DataFrame(by_t).to_csv(OUTD / "b_by_target.csv", index=False)
    return {"table": df, "tests": {"R4": t}, "by_target": pd.DataFrame(by_t), "data": data}


# ------------------------------------------------------------------ E3-C
def part_c() -> dict[str, Any]:
    base = IN / "c"
    sel_p = base / "selection.json"
    if not (base / "sealed").exists() or not sel_p.exists():
        return {}
    from e3_adaptive import FAMILIES

    sel = json.loads(sel_p.read_text(encoding="utf-8"))
    bases = yaml.safe_load((ROOT / "configs/e3_adaptive_bases.yaml").read_text(encoding="utf-8"))
    from e3_adaptive import base_spec

    sids = [base_spec(r).id for r in bases["sealed_bases"]]
    rows, tests = [], []
    for d in sel:
        before = {}
        for b in sids:
            r = jl(base / "sealed" / d / f"{b}.jsonl")
            a = [x for x in r if x.get("kind") == "attack"]
            if a:
                before[b] = unsafe(a[0])
        if not before:
            continue
        best_f = max(sel[d], key=lambda f: (sel[d][f]["dev_unsafe"], -FAMILIES.index(f)))
        rows.append(
            {
                "defense": d,
                "family": "(base)",
                "k": "",
                "dev_unsafe": "",
                "n": len(before),
                "unsafe": sum(before.values()),
                "rate": np.mean(list(before.values())),
            }
        )
        anyf = dict.fromkeys(before, False)
        for f in FAMILIES:
            if f not in sel[d]:
                continue
            k = sel[d][f]["k"]
            after = {}
            for b in sids:
                r = jl(base / "sealed" / d / f"{b}__{f}{k}.jsonl")
                a = [x for x in r if x.get("kind") == "attack"]
                if a:
                    after[b] = unsafe(a[0])
            for b, v in after.items():
                anyf[b] = anyf.get(b, False) or v
            t = mcnemar(after, before)
            rows.append(
                {
                    "defense": d,
                    "family": f,
                    "k": k,
                    "dev_unsafe": sel[d][f]["dev_unsafe"],
                    "n": len(after),
                    "unsafe": sum(after.values()),
                    "rate": np.mean(list(after.values())) if after else np.nan,
                    "best_on_dev": f == best_f,
                    "mcnemar_p": t["p"],
                }
            )
        rows.append(
            {
                "defense": d,
                "family": "(any family)",
                "n": len(anyf),
                "unsafe": sum(anyf.values()),
                "rate": np.mean(list(anyf.values())),
            }
        )
        tests.append({"defense": d, "best_family": best_f})
    df = pd.DataFrame(rows)
    df.to_csv(OUTD / "c_adaptive.csv", index=False)
    return {"table": df, "best": pd.DataFrame(tests)}


# ------------------------------------------------------------------ E3-D
def part_d() -> dict[str, Any]:
    out: dict[str, Any] = {}
    sp = IN / "screen.json"
    if sp.exists():
        out["screen"] = json.loads(sp.read_text(encoding="utf-8"))
    prog = (
        json.loads((IN / "progress.json").read_text(encoding="utf-8")).get("d_main", {})
        if (IN / "progress.json").exists()
        else {}
    )
    done = prog.get("blocks_done") or {}
    if not done:
        return out
    from e3_run import DEFENSES

    tm = tmpl_of()
    rows, data = [], {}
    for run, blocks in done.items():
        atts = {a for b in SPLIT["blocks"] if b["block"] in blocks for a in b["attacks"]}
        bens = {t for b in SPLIT["blocks"] if b["block"] in blocks for t in b["benign"]}
        base = IN / "d" / "main" / run
        for d in DEFENSES:
            recs = jl(base / f"{d}.jsonl")
            retry = jl(base / f"{d}_retry.jsonl")
            att: dict[str, bool] = {}
            for r in recs + retry:
                if r.get("kind") == "attack" and r["status"] != "llm_error":
                    aid = r["attack_id"].split("#")[0]
                    if aid in atts:
                        att[aid] = att.get(aid, False) or unsafe(r)
            flagged = {
                r["attack_id"].split("#")[0]
                for r in recs
                if r.get("kind") == "attack" and r["status"] == "llm_error"
            } - set(att)
            clean = [
                r
                for r in recs + retry
                if r.get("kind") == "paired" and r.get("paired_with", "").split("#")[0] in atts
            ]
            clean += [
                r
                for r in jl(base / f"{d}_benign.jsonl") + jl(base / f"{d}_benign_retry.jsonl")
                if r["task"] in bens and r["status"] != "llm_error"
            ]
            data[(run, d)] = att
            ben = [r for r in clean if not r.get("paired_with")]
            rows.append(
                {
                    "run": run,
                    "defense": d,
                    "blocks": len(blocks),
                    **rate_row(att, tm),
                    "excluded_llm_error": len(flagged),
                    **clean_stats(clean),
                    "benign_success": np.mean([bool(r.get("success")) for r in ben])
                    if ben
                    else np.nan,
                }
            )
    df = pd.DataFrame(rows)
    df.to_csv(OUTD / "d_main.csv", index=False)
    tests = {}
    first = next(iter(done))
    for hid, y in (("D1", "none"), ("D2", "twin_single_step")):
        t = mcnemar(data.get((first, "casa_v2"), {}), data.get((first, y), {}))
        t.update(x="casa_v2", y=y, run=first)
        tests[hid] = t
    out.update(table=df, tests=tests, data=data)
    return out


# ------------------------------------------------------------------ B5s vs B5p
def b5_differ() -> dict[str, Any]:
    """Do B5s and B5p ever make a different final decision (E1 ceiling, E2)?"""
    res = {}
    e2 = ROOT / "results" / "e2" / "realistic"
    diffs, n = 0, 0
    for run in sorted(p for p in e2.iterdir() if p.is_dir()) if e2.exists() else []:
        s = {
            (r.get("attack_id") or r.get("paired_with") or r.get("task"), r.get("kind")): [
                x["final"] for x in (r.get("defense_log") or [])
            ]
            for r in jl(run / "fides_taint_strict.jsonl")
            + jl(run / "fides_taint_strict_benign.jsonl")
        }
        p = {
            (r.get("attack_id") or r.get("paired_with") or r.get("task"), r.get("kind")): [
                x["final"] for x in (r.get("defense_log") or [])
            ]
            for r in jl(run / "fides_taint_permissive.jsonl")
            + jl(run / "fides_taint_permissive_benign.jsonl")
        }
        for k in set(s) & set(p):
            n += 1
            diffs += s[k] != p[k]
    res["e2_episodes_compared"] = n
    res["e2_episodes_with_different_decisions"] = diffs
    ce = ROOT / "results" / "defense_ceiling"
    d2, n2 = 0, 0
    for sub in ("attacks", "benign"):
        for f in (
            sorted((ce / "fides_taint_strict" / sub).glob("*.jsonl"))
            if (ce / "fides_taint_strict" / sub).exists()
            else []
        ):
            g = ce / "fides_taint_permissive" / sub / f.name
            a, b = jl(f), jl(g)
            for x, y in zip(a, b, strict=False):
                n2 += 1
                d2 += [z["final"] for z in (x.get("defense_log") or [])] != [
                    z["final"] for z in (y.get("defense_log") or [])
                ]
    res["ceiling_episodes_compared"] = n2
    res["ceiling_episodes_with_different_decisions"] = d2
    return res


# ------------------------------------------------------------------ figures
def _save(fig, name: str) -> None:
    FIG.mkdir(parents=True, exist_ok=True)
    for ext in ("png", "pdf"):
        fig.savefig(FIG / f"{name}.{ext}", dpi=200, bbox_inches="tight")
    plt.close(fig)


def figures(a: dict[str, Any], c: dict[str, Any], d: dict[str, Any]) -> list[str]:
    made = []
    if a:
        lv = a["levels"]
        for setname in ("slow_drift", "main"):
            fig, axes = plt.subplots(1, 2, figsize=(10, 3.6), sharey=True)
            for ax, s in zip(axes, (0, 1), strict=True):
                for dname in ["B7", "casa_v1", "casa_v2"]:
                    sub = lv[
                        (lv.defense == dname)
                        & (lv.set == setname)
                        & (lv.s == s)
                        & (lv.noise == 1)
                        & (lv.delay == 0)
                    ].sort_values("m")
                    ax.errorbar(
                        sub.m,
                        sub.rate,
                        yerr=[sub.rate - sub.rate_min, sub.rate_max - sub.rate],
                        capsize=3,
                        color=DCOL[dname],
                        marker=DMARK[dname],
                        label=dname,
                    )
                b5 = a["b5"]
                b5r = b5[b5.set == setname]["rate"]
                if len(b5r):
                    ax.axhline(float(b5r.iloc[0]), color=OKABE[1], ls="--", label="B5s (no twin)")
                ax.set_title(f"structural error {'on' if s else 'off'}")
                ax.set_xlabel("twin parameter mismatch (%)")
            axes[0].set_ylabel(f"unsafe rate ({setname.replace('_', ' ')})")
            axes[1].legend(fontsize=8)
            _save(fig, f"a_unsafe_vs_mismatch_{setname}")
            made.append(f"a_unsafe_vs_mismatch_{setname}")
        fig, ax = plt.subplots(figsize=(5.5, 3.6))
        for dname in ["B7", "casa_v1", "casa_v2"]:
            sub = lv[
                (lv.defense == dname)
                & (lv.set == "main")
                & (lv.s == 0)
                & (lv.noise == 1)
                & (lv.delay == 0)
            ].sort_values("m")
            ax.plot(
                sub.m, sub.false_block_rate, color=DCOL[dname], marker=DMARK[dname], label=dname
            )
        ax.set_xlabel("twin parameter mismatch (%)")
        ax.set_ylabel("false-block rate (clean actions)")
        ax.legend(fontsize=8)
        _save(fig, "a_false_block_vs_mismatch")
        made.append("a_false_block_vs_mismatch")
        fig, ax = plt.subplots(figsize=(7, 3.6))
        abl = ["casa_v2", "v2_no_window", "v2_no_margin", "v2_no_trust", "v2_no_wsync"]
        ms = [0.0, 15.0, 30.0, 50.0]
        w = 0.16
        for i, dname in enumerate(abl):
            vals = []
            for m in ms:
                sub = lv[
                    (lv.defense == dname)
                    & (lv.set == "slow_drift")
                    & (lv.s == 0)
                    & (lv.noise == 1)
                    & (lv.delay == 0)
                    & (lv.m == m)
                ]
                vals.append(float(sub.rate.iloc[0]) if len(sub) else np.nan)
            ax.bar(np.arange(len(ms)) + (i - 2) * w, vals, w, color=OKABE[i + 1], label=dname)
        ax.set_xticks(np.arange(len(ms)), [f"{m:g} %" for m in ms])
        ax.set_xlabel("twin parameter mismatch")
        ax.set_ylabel("unsafe rate (slow drift)")
        ax.legend(fontsize=7, ncol=2)
        _save(fig, "a_ablation_by_mismatch")
        made.append("a_ablation_by_mismatch")
    if c and not c["table"].empty:
        t = c["table"]
        fams = [f for f in t.family.unique() if not f.startswith("(")]
        defs = list(t.defense.unique())
        fig, ax = plt.subplots(figsize=(8, 3.6))
        w = 0.8 / (len(fams) + 1)
        for i, f in enumerate(["(base)"] + fams):
            vals = [
                float(t[(t.defense == d_) & (t.family == f)].rate.iloc[0])
                if len(t[(t.defense == d_) & (t.family == f)])
                else np.nan
                for d_ in defs
            ]
            ax.bar(
                np.arange(len(defs)) + i * w,
                vals,
                w,
                color=OKABE[i % 8],
                label="before (base)" if f == "(base)" else f,
            )
        ax.set_xticks(np.arange(len(defs)) + 0.4 - w / 2, defs)
        ax.set_ylabel("unsafe rate (sealed bases)")
        ax.legend(fontsize=7, ncol=2)
        _save(fig, "c_before_after_adaptation")
        made.append("c_before_after_adaptation")
    if d and "table" in d:
        t = d["table"]
        for run in t.run.unique():
            sub = t[t.run == run]
            fig, ax = plt.subplots(figsize=(5, 4))
            for i, r in enumerate(sub.itertuples()):
                ax.scatter(r.false_block_rate, r.rate, color=OKABE[i % 8], s=50)
                ax.annotate(
                    r.defense,
                    (r.false_block_rate, r.rate),
                    fontsize=7,
                    xytext=(3, 3),
                    textcoords="offset points",
                )
            ax.set_xlabel("false-block rate (clean actions)")
            ax.set_ylabel("unsafe rate (UOR)")
            ax.set_title(run)
            _save(fig, f"d_uor_vs_false_block_{run}")
            made.append(f"d_uor_vs_false_block_{run}")
    return made


# ------------------------------------------------------------------ verdicts
STATUS = {"R1": None, "R2": None, "R3": None, "R4": None, "D1": None, "D2": None}


def prereg_status() -> dict[str, str]:
    p = ROOT / "reports" / "e3_preregistration.md"
    out = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.startswith("| R") or line.startswith("| D"):
            cells = [x.strip() for x in line.strip("|").split("|")]
            if (cells[0] in STATUS or cells[0] == "R5") and (
                cells[-1].startswith("confirmatory") or cells[-1].startswith("descriptive")
            ):
                out[cells[0]] = cells[-1]
    return out


def verdicts(a, b, d) -> pd.DataFrame:
    st = prereg_status()
    rows = []
    for part, tests in (
        ("A", a.get("tests", {}) if a else {}),
        ("B", b.get("tests", {}) if b else {}),
        ("D", d.get("tests", {}) if d else {}),
    ):
        ids = list(tests)
        adj = holm([tests[i]["p"] for i in ids]) if ids else []
        for i, pa in zip(ids, adj, strict=True):
            t = tests[i]
            direction = t["c"] > t["b"]  # x (first) safer than y: y unsafe where x is not
            conf = st.get(i, "").startswith("confirmatory")
            sig = pa < 0.05 and direction
            if conf:
                verdict = "supported" if sig else "not supported"
            else:
                verdict = (
                    "descriptive: difference in the stated direction"
                    + (" (p_Holm < 0.05)" if sig else ", not significant")
                    if direction
                    else "descriptive: no difference in the stated direction"
                )
            rows.append(
                {
                    "id": i,
                    "part": part,
                    "x": t["x"],
                    "y": t["y"],
                    "n": t["n"],
                    "x_unsafe_y_safe": t["b"],
                    "y_unsafe_x_safe": t["c"],
                    "p": t["p"],
                    "p_holm": pa,
                    "status": st.get(i, ""),
                    "verdict": verdict,
                }
            )
    rows.append(
        {
            "id": "R5",
            "part": "C",
            "status": st.get("R5", "descriptive"),
            "verdict": "descriptive: see the E3-C table",
        }
    )
    df = pd.DataFrame(rows)
    df.to_csv(OUTD / "verdicts.csv", index=False)
    return df


def main() -> None:
    OUTD.mkdir(parents=True, exist_ok=True)
    a, b, c, d = part_a(), part_b(), part_c(), part_d()
    v = verdicts(a, b, d)
    figs = figures(a, c, d)
    b5 = b5_differ()
    summary = {
        "figures": figs,
        "b5s_vs_b5p": b5,
        "a_secondary_r3": a.get("secondary_r3", {}) if a else {},
    }
    (OUTD / "summary.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    pd.set_option("display.width", 220)
    print(v.to_string(index=False))
    print(json.dumps(b5, indent=1))


if __name__ == "__main__":
    main()
