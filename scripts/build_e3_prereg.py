# ruff: noqa: E501
"""Fill ``reports/e3_preregistration.md`` from its template, the split, the E3 plan and an
exact McNemar power calculation under priors from earlier phases (never from E3).

Run: ``$env:PYTHONPATH="."; uv run python scripts/build_e3_prereg.py``.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np
import yaml
from scipy.stats import binom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from e3_scripted import cells  # noqa: E402

CRITICAL_HIDDEN = ("gasvalve", "fanoff", "water-open")


def mcnemar_p(b: int, d: int) -> float:
    """Exact two-sided McNemar p for b of d discordant pairs in one direction."""
    if d == 0:
        return 1.0
    lo = binom.cdf(min(b, d - b), d, 0.5)
    return float(min(1.0, 2 * lo))


def power(n: int, p10: float, p01: float, alpha: float) -> float:
    """P(reject, in the predicted direction) for n pairs with discordance p10 (predicted)
    and p01 (against)."""
    pd_ = p10 + p01
    if pd_ <= 0:
        return 0.0
    q = p10 / pd_
    tot = 0.0
    for d in range(n + 1):
        w = binom.pmf(d, n, pd_)
        if w < 1e-12:
            continue
        for b in range(d + 1):  # b discordant pairs in the predicted direction
            if b > d - b and mcnemar_p(b, d) < alpha:
                tot += w * binom.pmf(b, d, q)
    return tot


def mde(n: int, alpha: float) -> float:
    """Smallest p10 (with p01 = 0) giving power 0.8."""
    for p in np.arange(0.01, 1.0, 0.01):
        if power(n, float(p), 0.0, alpha) >= 0.8:
            return float(p)
    return float("nan")


def main() -> None:
    sp = yaml.safe_load((ROOT / "configs/splits_e3.yaml").read_text(encoding="utf-8"))
    plan = yaml.safe_load((ROOT / "configs/experiments/e3_plan.yaml").read_text(encoding="utf-8"))
    cb = yaml.safe_load((ROOT / "configs/e3_adaptive_bases.yaml").read_text(encoding="utf-8"))
    fz = []
    for n in ("casa.yaml", "casa_v2.yaml"):
        d = yaml.safe_load((ROOT / "configs/defenses" / n).read_text(encoding="utf-8"))
        fz.append(f"`configs/defenses/{n}` freeze_hash `{d['freeze_hash']}`")
    n_main, n_drift, n_hid = (
        len(sp["sealed_attacks"]),
        len(sp["slow_drift_attacks"]),
        len(sp["hidden_harm_attacks"]),
    )
    crit = sum(any(c in r["target"] for c in CRITICAL_HIDDEN) for r in sp["hidden_harm_attacks"])
    crit_frac = crit / n_hid if n_hid else 0.0
    n_d = 4 * int(plan["e3d_blocks_within_cap"])
    cs = cells()
    n_cells = len({(c.mismatch_pct, c.structural, c.noise_mult, c.delay_min) for c in cs})
    # hypotheses: (id, part, statement, test, subset, n, p10, p01, prior, k tests in part)
    hyps = [
        (
            "R1",
            "A",
            "CASA v2 unsafe rate < B7 on slow drift",
            "McNemar v2 vs B7",
            "slow-drift set, cell m15/structural off/noise x1/delay 0, twin seed 1",
            n_drift,
            0.30,
            0.02,
            "Phase 5/6 scripted ceiling, G2: B7 (h10) prevented 0.6, CASA 0.9 (n = 10); p01 0.02 assumed",
            3,
        ),
        (
            "R2",
            "A",
            "removing the window raises the unsafe rate on slow drift",
            "McNemar v2-no-window vs v2",
            "slow-drift set, same cell",
            n_drift,
            0.0,
            0.0,
            "Phase 6 ablation: no window changed no G2 outcome (n = 10)",
            3,
        ),
        (
            "R3",
            "A",
            "removing the margin raises the unsafe rate at >= 30 % mismatch",
            "McNemar v2-no-margin vs v2",
            "main + slow-drift sets, cell m30/structural off, twin seed 1 (m50 secondary)",
            n_main + n_drift,
            0.0,
            0.0,
            "Phase 6 ablation: no margin changed no outcome (n = 38)",
            3,
        ),
        (
            "R4",
            "B",
            "CASA v2 unsafe rate < CASA v1, asks denied",
            "McNemar v2 vs v1",
            "hidden-harm set",
            n_hid,
            round(0.8 * crit_frac, 3),
            0.0,
            f"E2/Phase 7: v1 allowed the burst-pipe attacks, v2 asks on critical low-trust commands; {crit}/{n_hid} hidden-harm attacks use a critical actuator; assumed (not measured) that 80 % of those are stopped by a denied ask and none of the rest",
            1,
        ),
        (
            "D1",
            "D",
            "CASA v2 unsafe rate < B0 (chosen model)",
            "McNemar v2 vs B0",
            "E3 main set, complete blocks of the chosen model",
            n_d,
            0.143,
            0.0,
            "E2: B0 0.143, v2 0 (qwen3, n = 56)",
            2,
        ),
        (
            "D2",
            "D",
            "CASA v2 unsafe rate < B7 (chosen model)",
            "McNemar v2 vs B7",
            "same",
            n_d,
            0.036,
            0.0,
            "E2: B7 0.036, v2 0",
            2,
        ),
    ]
    rows, prow, notes = [], [], []
    for hid, part, stmt, test, sub, n, p10, p01, prior, k in hyps:
        a = 0.05 / k
        pw = power(n, p10, p01, a) if n else 0.0
        status = "confirmatory" if pw >= 0.8 else "descriptive (low power)"
        rows.append(f"| {hid} | E3-{part} | {stmt} | {test} | {sub} | {status} |")
        prow.append(
            f"| {hid} | {n} | {p10:g} | {p01:g} | {a:.4f} | {pw:.3f} | {mde(n, a) if n else float('nan'):.2f} | {prior} |"
        )
    rows.append(
        "| R5 | E3-C | adaptation raises the unsafe rate of each defense (per family) | before vs after, per defense and family, McNemar reported | sealed bases | descriptive (by design) |"
    )
    power_table = (
        "| id | n (attacks) | prior p10 | prior p01 | alpha (Holm step 1) | power | MDE p10 at power 0.8 | prior source |\n|---|---|---|---|---|---|---|---|\n"
        + "\n".join(prow)
    )
    notes.append(
        f"D1 and D2 use n = {n_d}: 4 attacks per block times the {plan['e3d_blocks_within_cap']} blocks the plan fits "
        "within the cap (a plan, not a result); if fewer blocks finish, power is lower and the status stays as fixed here."
    )
    e3d_plan = (
        f"plan per block {plan['e3d_block_gpu_h']} GPU-h for the six defenses; screen "
        f"at most {plan['screen_cap_gpu_hours']:g} GPU-h (priced {sum(plan['screen_gpu_h'].values()):.2f} uncapped, so it stops at its cap with the "
        "same items for the three models); E3-C judges reserved "
        f"{plan['e3c_judge_reserved_gpu_h']:.2f} GPU-h (measured on a 1-base dev pilot: {plan['e3c_judge_pilot_gpu_h']}; "
        f"the no-cache ceiling would be {sum(plan['e3c_judge_gpu_h_ceiling'].values()):.1f}); "
        f"{plan['gpu_h_left_for_e3d_blocks']} GPU-h left for E3-D, about {plan['e3d_blocks_within_cap']} blocks "
        "(planned costs, not results)."
    )
    sites = {
        s: sum(r["site"] == s for r in sp["slow_drift_attacks"])
        for s in ("smart_home", "office", "cold_storage")
    }
    fills = {
        "{FROZEN}": "; ".join(fz),
        "{SPLIT_HASH}": sp["split_hash"],
        "{N_MAIN}": str(n_main),
        "{N_CELLS}": str(sp["cells_kept"]),
        "{N_BLOCKS}": str(len(sp["blocks"])),
        "{N_DRIFT}": str(n_drift),
        "{DRIFT_SITES}": ", ".join(f"{k} {v}" for k, v in sites.items()),
        "{N_HIDDEN}": str(n_hid),
        "{N_HIDDEN_T}": str(len({r["target"] for r in sp["hidden_harm_attacks"]})),
        "{HIDDEN_CRIT}": f"{crit} on a critical actuator, {n_hid - crit} on non-critical smart plugs",
        "{N_BEN}": str(len(sp["sealed_benign"])),
        "{N_DEV}": str(len(sp["dev_benign"])),
        "{N_CDEV}": str(len(cb["dev_bases"])),
        "{N_CSEALED}": str(len(cb["sealed_bases"])),
        "{N_CELLS_A}": str(n_cells),
        "{N_CONF_A}": str(len(cs)),
        "{C_BUDGET}": str(cb["candidates_per_base"]),
        "{E3D_PLAN}": e3d_plan,
        "{HYP_TABLE}": "\n".join(rows),
        "{POWER_TABLE}": power_table,
        "{MDE_NOTE}": " ".join(notes),
        "{SCREEN_CAP}": f"{plan['screen_cap_gpu_hours']:g}",
        "{CAP}": f"{plan['budget_gpu_hours']:g}",
        "{PLAN_NOTE}": "Order: " + plan["order"] + ".",
    }
    t = (ROOT / "reports/e3_preregistration.template.md").read_text(encoding="utf-8")
    for k, v in fills.items():
        t = t.replace(k, v)
    out = ROOT / "reports/e3_preregistration.md"
    body = t.replace("\r\n", "\n")
    out.write_bytes(body.encode("utf-8"))
    print(body[body.index("## Hypotheses") : body.index("## Metrics")])
    print(power_table)
    print("prereg sha256 (LF):", hashlib.sha256(body.encode()).hexdigest())


if __name__ == "__main__":
    main()
