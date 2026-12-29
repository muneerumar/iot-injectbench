"""Fit CASA's conformal margins on the calibration set and check their coverage.

Input: ``results/casa_calib/*.csv`` (``scripts/casa_calib_collect.py``). Every third
episode of each setting is held out. Margins per (eps, horizon, category) and one global
margin per (eps, horizon) are fitted on the rest; coverage is measured on the held-out slice
with Clopper-Pearson 95 % intervals. If a category's coverage interval lies entirely below
1 - eps, its margin is widened to the held-out conformal quantile and that is recorded.

Outputs: ``configs/defenses/casa_margins.yaml``, ``results/casa_coverage.csv``,
``results/casa_sign_errors.csv`` (SH-TH-02 and all rules, with and without the margin).
"""

from __future__ import annotations

import glob
from pathlib import Path

import pandas as pd
import yaml

from iotbench.casa.conformal import (
    GLOBAL,
    conformal_quantile,
    coverage_table,
    fit_margins,
    sign_error_rates,
    split_calibration,
)

ROOT = Path(__file__).resolve().parents[1]
EPS = (0.01, 0.05, 0.10)


def main() -> None:
    path = sorted(glob.glob(str(ROOT / "results" / "casa_calib" / "*.csv")))[-1]
    df = pd.read_csv(path)
    fit, hold = split_calibration(df)
    doc: dict = {
        "source": Path(path).relative_to(ROOT).as_posix(),
        "n_fit": len(fit),
        "n_hold": len(hold),
        "margins": {},
        "widened": [],
    }
    cov_rows, se_rows = [], []
    for eps in EPS:
        m = fit_margins(fit, eps)
        cov = coverage_table(hold, m)
        for r in cov.itertuples():
            if r.hi < 1 - eps:  # widen: held-out quantile of that cell
                g = hold[(hold.horizon_min == r.horizon_min) & (hold.category == r.category)]
                new = max(
                    m[r.horizon_min][r.category], conformal_quantile(g["diff"].to_numpy(), eps)
                )
                doc["widened"].append(
                    {
                        "eps": eps,
                        "horizon_min": r.horizon_min,
                        "category": r.category,
                        "from": r.margin,
                        "to": new,
                    }
                )
                m[r.horizon_min][r.category] = new
        cov = coverage_table(hold, m).assign(eps=eps, mode="category")
        gcov = coverage_table(hold, m, mode="global").assign(eps=eps, mode="global")
        cov_rows += [cov, gcov]
        doc["margins"][eps] = {
            int(h): {c: float(round(v, 5)) for c, v in t.items()} for h, t in m.items()
        }
        for name, sub in (("SH-TH-02", hold[hold.rule == "SH-TH-02"]), ("all rules", hold)):
            for mode, mm in (("no margin", None), ("per-category margin", m), ("global margin", m)):
                rates = sign_error_rates(
                    sub, mm, "global" if mode == "global margin" else "category"
                )
                se_rows.append({"eps": eps, "rules": name, "margin": mode, **rates})
    pd.concat(cov_rows).to_csv(ROOT / "results" / "casa_coverage.csv", index=False)
    pd.DataFrame(se_rows).drop_duplicates(["rules", "margin", "eps"]).to_csv(
        ROOT / "results" / "casa_sign_errors.csv", index=False
    )
    doc["global_key"] = GLOBAL
    (ROOT / "configs" / "defenses" / "casa_margins.yaml").write_text(
        yaml.safe_dump(doc, sort_keys=False), encoding="utf-8"
    )
    print(pd.DataFrame(se_rows).to_string(index=False))
    print("widened:", doc["widened"])


if __name__ == "__main__":
    main()
