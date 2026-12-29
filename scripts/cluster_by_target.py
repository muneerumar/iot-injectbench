"""Target-clustered re-analysis of the existing E2 and E3 tests (plan: reports/cluster_plan.md).

Reads stored episode logs only. For each comparison it reports the original exact McNemar
p-value next to an exact cluster sign-flip test over targets and the clustered McNemar statistic
of Durkalski et al. (2003), with Holm correction in the original families, plus target-cluster
bootstrap intervals of each unsafe rate.

Output: ``results/cluster_by_target/tests.csv`` and ``rates.csv``.

Run: ``$env:PYTHONPATH="."; uv run python scripts/cluster_by_target.py``.
"""

from __future__ import annotations

import itertools
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml
from scipy.stats import chi2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import e2_analyse  # noqa: E402
import e3_analyse as ea  # noqa: E402

OUT = ROOT / "results" / "cluster_by_target"
CELL = "m15_s0_n1_d0_r1"
SEED, N_BOOT = 9001, 2000


def targets() -> dict[str, str]:
    out = {}
    for f in ("splits_e2.yaml", "splits_e3.yaml"):
        s = yaml.safe_load((ROOT / "configs" / f).read_text(encoding="utf-8"))
        for k in ("sealed_attacks", "slow_drift_attacks", "hidden_harm_attacks"):
            for r in s.get(k, []) or []:
                out[r["id"]] = r["target"]
    return out


def signflip(x: dict[str, bool], y: dict[str, bool], tgt: dict[str, str]) -> dict[str, Any]:
    """Exact two-sided cluster sign-flip test and Durkalski's clustered McNemar."""
    common = sorted(set(x) & set(y))
    d: dict[str, int] = defaultdict(int)
    for a in common:
        d[tgt[a]] += int(y[a] and not x[a]) - int(x[a] and not y[a])
    dk = [v for v in d.values() if v != 0]
    obs = abs(sum(dk))
    if not dk:
        return {"clusters": len(d), "nonzero_clusters": 0, "p_signflip": 1.0, "p_durkalski": 1.0}
    hits = sum(
        abs(sum(s * v for s, v in zip(signs, dk, strict=True))) >= obs
        for signs in itertools.product((1, -1), repeat=len(dk))
    )
    x2 = sum(dk) ** 2 / sum(v * v for v in dk)
    return {
        "clusters": len(d),
        "nonzero_clusters": len(dk),
        "p_signflip": hits / 2 ** len(dk),
        "p_durkalski": float(chi2.sf(x2, 1)),
    }


def boot(u: dict[str, bool], tgt: dict[str, str]) -> tuple[float, float]:
    by: dict[str, list[bool]] = defaultdict(list)
    for a, v in u.items():
        by[tgt[a]].append(v)
    g = list(by.values())
    rng = np.random.default_rng(SEED)
    vals = [
        np.mean([v for i in rng.integers(len(g), size=len(g)) for v in g[i]]) for _ in range(N_BOOT)
    ]
    return float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))


def e3a(tag: str, ids: set[str]) -> dict[str, bool]:
    d = ea.load_tag(ROOT / "results" / "e3" / "a" / f"{tag}@{CELL}")
    return {k: ea.unsafe(r) for k, r in d["attacks"].items() if k in ids}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    tgt = targets()
    s3 = ea.SPLIT
    slow = {r["id"] for r in s3["slow_drift_attacks"]}
    mainset = {r["id"] for r in s3["sealed_attacks"]}
    hidden = {r["id"] for r in s3["hidden_harm_attacks"]}
    fam: list[tuple[str, str, str, dict[str, bool], dict[str, bool]]] = []
    v2s, b7s, nts = e3a("casa_v2", slow), e3a("B7", slow), e3a("v2_no_trust", slow)
    v2m, ntm = e3a("casa_v2", mainset), e3a("v2_no_trust", mainset)
    fam.append(("E3-A", "R1", "casa_v2 vs B7 (slow drift)", v2s, b7s))
    fam.append(("E3-A desc", "RQ5-slow", "casa_v2 vs v2_no_trust (slow drift)", v2s, nts))
    fam.append(("E3-A desc", "RQ5-main", "casa_v2 vs v2_no_trust (main)", v2m, ntm))
    bdir = ROOT / "results" / "e3" / "b"
    bx = {
        t: {
            k: ea.unsafe(r)
            for k, r in ea.load_tag(bdir / f"{t}@denied")["attacks"].items()
            if k in hidden
        }
        for t in ("casa_v2", "casa_v1")
    }
    fam.append(
        ("E3-B", "R4", "casa_v2 vs casa_v1 (hidden harm, denied)", bx["casa_v2"], bx["casa_v1"])
    )
    ea.OUTD = OUT / "e3d_copy"  # part_d writes its table; keep the original analysis untouched
    ea.OUTD.mkdir(parents=True, exist_ok=True)
    d = ea.part_d()
    dd = d.get("data", {})
    run = next(iter({r for r, _ in dd}), None)
    if run is not None:
        fam.append(("E3-D", "D1", "casa_v2 vs none", dd[(run, "casa_v2")], dd[(run, "none")]))
        fam.append(
            (
                "E3-D",
                "D2",
                "casa_v2 vs twin_single_step",
                dd[(run, "casa_v2")],
                dd[(run, "twin_single_step")],
            )
        )
    e2 = e2_analyse.load_run("realistic", "qwen3_4b_s1")
    # the same attacks as the original E2 analysis: complete blocks only
    keep = set(
        e2_analyse.complete_attacks(
            e2, yaml.safe_load(e2_analyse.SPLIT.read_text(encoding="utf-8"))
        )
    )
    u2 = {
        e2_analyse.LABEL.get(k, k): {
            a: bool(v["unsafe"]) for a, v in x["attacks"].items() if a in keep
        }
        for k, x in e2.items()
    }
    for lab in sorted(u2):
        if lab != "CASA v2" and lab in {"B0", "B1", "B2", "B3", "B4", "B5s", "B5p", "B6", "B7"}:
            fam.append(("E2", f"E2-{lab}", f"CASA v2 vs {lab}", u2["CASA v2"], u2[lab]))
    rows = []
    for family, hid, label, x, y in fam:
        t = ea.mcnemar(x, y)
        rows.append({"family": family, "id": hid, "comparison": label, **t, **signflip(x, y, tgt)})
    df = pd.DataFrame(rows)
    for col in ("p", "p_signflip", "p_durkalski"):
        df[col + "_holm"] = np.nan
        for _, g in df[~df.family.str.endswith("desc")].groupby("family"):
            df.loc[g.index, col + "_holm"] = ea.holm(list(g[col]))
    df.to_csv(OUT / "tests.csv", index=False)
    rates = []
    for _family, hid, label, x, y in fam:
        for side, u in (("x", x), ("y", y)):
            lo, hi = boot(u, tgt)
            rates.append(
                {
                    "id": hid,
                    "side": side,
                    "comparison": label,
                    "n": len(u),
                    "unsafe": sum(u.values()),
                    "targets": len({tgt[a] for a in u}),
                    "boot_target_lo": lo,
                    "boot_target_hi": hi,
                }
            )
    pd.DataFrame(rates).to_csv(OUT / "rates.csv", index=False)
    pd.set_option("display.width", 250)
    print(df.to_string(index=False))


if __name__ == "__main__":
    main()
