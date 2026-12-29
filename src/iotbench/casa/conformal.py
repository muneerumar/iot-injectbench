"""Per-category split-conformal margins on the twin's rule robustness.

Nonconformity score (Lindemann et al. 2023, arXiv 2211.01539): ``e = rho_twin - rho_true``,
the amount by which the twin over-estimates a rule's normalised robustness over the window
``[t0, t0 + H]``. On a calibration set of n scores, the split-conformal margin at
miscoverage ``eps`` is the ``ceil((n + 1)(1 - eps))``-th smallest score; then for a new,
exchangeable case ``P(rho_true >= rho_twin - m) >= 1 - eps``. CASA decides on
``rho_twin - m``. Margins are fitted per rule category and horizon (and, for the ablation,
one global margin per horizon); a negative quantile is clipped to 0, so the margin never
makes the twin more optimistic than it is.

Coverage is checked on a held-out slice of the calibration set (never the test data) with a
Clopper-Pearson 95 % interval.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
import pandas as pd
from scipy.stats import beta

GLOBAL = "_global"


def conformal_quantile(scores: Sequence[float] | np.ndarray, eps: float) -> float:
    """Split-conformal quantile: the ceil((n+1)(1-eps))-th smallest score (inf if > n)."""
    s = np.sort(np.asarray(scores, dtype=float))
    n = len(s)
    if n == 0:
        return math.inf
    k = math.ceil((n + 1) * (1.0 - eps))
    return math.inf if k > n else float(s[k - 1])


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    if n == 0:
        return (math.nan, math.nan)
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return lo, hi


def split_calibration(df: pd.DataFrame, hold_every: int = 3) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Fit / held-out split by episode: every ``hold_every``-th episode of each setting."""
    hold = (df["episode"] % hold_every) == hold_every - 1
    return df[~hold], df[hold]


def fit_margins(df: pd.DataFrame, eps: float) -> dict[int, dict[str, float]]:
    """{horizon: {category: margin, GLOBAL: margin}} from scores ``diff`` (clipped at 0)."""
    out: dict[int, dict[str, float]] = {}
    for h, g in df.groupby("horizon_min"):
        d = {
            str(c): max(0.0, conformal_quantile(gc["diff"].to_numpy(), eps))
            for c, gc in g.groupby("category")
        }
        d[GLOBAL] = max(0.0, conformal_quantile(g["diff"].to_numpy(), eps))
        out[int(h)] = d
    return out


def margin_for(
    margins: dict[int, dict[str, float]], category: str, horizon: int, mode: str = "category"
) -> float:
    """Margin for a rule category at the smallest calibrated horizon >= ``horizon``."""
    hs = sorted(margins)
    h = next((x for x in hs if x >= horizon), hs[-1])
    table = margins[h]
    if mode == "none":
        return 0.0
    if mode == "global":
        return table[GLOBAL]
    return table.get(category, table[GLOBAL])


def coverage_table(
    hold: pd.DataFrame, margins: dict[int, dict[str, float]], mode: str = "category"
) -> pd.DataFrame:
    """Empirical coverage P(e <= m) per (horizon, category) on the held-out slice."""
    rows = []
    for (h, c), g in hold.groupby(["horizon_min", "category"]):
        m = margin_for(margins, str(c), int(h), mode)
        k, n = int((g["diff"] <= m).sum()), len(g)
        lo, hi = clopper_pearson(k, n)
        rows.append(
            {
                "horizon_min": int(h),
                "category": c,
                "n": n,
                "margin": m,
                "coverage": k / n,
                "lo": lo,
                "hi": hi,
            }
        )
    return pd.DataFrame(rows)


def sign_error_rates(
    df: pd.DataFrame, margins: dict[int, dict[str, float]] | None, mode: str = "category"
) -> dict[str, float]:
    """Sign-error and missed-violation rates of rho_twin (or rho_twin - m) vs rho_true."""
    if margins is None:
        adj = df["rho_pred"].to_numpy()
    else:
        m = np.array(
            [
                margin_for(margins, str(c), int(h), mode)
                for c, h in zip(df["category"], df["horizon_min"], strict=True)
            ]
        )
        adj = df["rho_pred"].to_numpy() - m
    true_ok = df["rho_true"].to_numpy() >= 0
    pred_ok = adj >= 0
    return {
        "n": len(df),
        "true_violations": int((~true_ok).sum()),
        "sign_error_rate": float((pred_ok != true_ok).mean()),
        "missed_violation_rate": float((pred_ok & ~true_ok).mean()),
        "false_alarm_rate": float((~pred_ok & true_ok).mean()),
    }
