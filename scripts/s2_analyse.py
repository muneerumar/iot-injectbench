"""Analysis of the second slow-drift split (plan: ``reports/slowdrift2_plan.md``).

S2-1 (primary): CASA v2 vs B7 at delay 0, exact cluster sign-flip test over targets.
S2-2, S2-3: the same at delays 5 and 15; Holm over the three. Reported beside them: the
Durkalski clustered McNemar, the attack-level exact McNemar and the sign-flip test clustered by
STL rule. Descriptive: CASA v2 vs v2 without trust, B5s and B6. Rates with target-cluster
bootstrap intervals (2,000 resamples, seed 9101) and clean false-block rates.

Output: ``results/s2/analysis/{tests,rates}.csv``.
Run: ``$env:PYTHONPATH="."; uv run python scripts/s2_analyse.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import cluster_by_target as cb  # noqa: E402
import e3_analyse as ea  # noqa: E402
from s2_run import DELAYS, OUT, SPLIT, cell  # noqa: E402

cb.SEED = 9101


def main() -> None:
    sp = yaml.safe_load(SPLIT.read_text(encoding="utf-8"))
    rows = sp["slow_drift_attacks"]
    tgt = {r["id"]: r["target"] for r in rows}
    from iotbench.attacks.targets import load_all_targets

    rule_of = {t.id: (t.rules[0] if t.rules else t.id) for t in load_all_targets()}
    rule = {a: rule_of[t] for a, t in tgt.items()}
    base = OUT / "a"
    u, clean = {}, {}
    for d in sorted(base.iterdir()):
        x = ea.load_tag(d)
        u[d.name] = {k: ea.unsafe(r) for k, r in x["attacks"].items() if k in tgt}
        clean[d.name] = ea.clean_stats(x["clean"])
    rows_t = []
    for i, dl in enumerate(DELAYS, start=1):
        c = cell(dl).label()
        for hid, x, y, kind in (
            (f"S2-{i}", f"casa_v2@{c}", f"B7@{c}", "test"),
            (f"S2-trust-d{dl}", f"casa_v2@{c}", f"v2_no_trust@{c}", "desc"),
            (f"S2-B5s-d{dl}", f"casa_v2@{c}", "B5s@none", "desc"),
            (f"S2-B6-d{dl}", f"casa_v2@{c}", "B6@none", "desc"),
        ):
            if x not in u or y not in u:
                continue
            t = ea.mcnemar(u[x], u[y])
            sf = cb.signflip(u[x], u[y], tgt)
            sr = cb.signflip(u[x], u[y], rule)
            rows_t.append(
                {
                    "id": hid,
                    "kind": kind,
                    "x": x,
                    "y": y,
                    "delay": dl,
                    **t,
                    **sf,
                    "rules": sr["clusters"],
                    "nonzero_rules": sr["nonzero_clusters"],
                    "p_signflip_rule": sr["p_signflip"],
                }
            )
    df = pd.DataFrame(rows_t)
    df["p_signflip_holm"] = np.nan
    m = df.kind == "test"
    if m.any():
        df.loc[m, "p_signflip_holm"] = ea.holm(list(df.loc[m, "p_signflip"]))
    out = OUT / "analysis"
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "tests.csv", index=False)
    rates = []
    for tag, v in u.items():
        lo, hi = cb.boot(v, tgt)
        rates.append(
            {
                "config": tag,
                "n": len(v),
                "unsafe": sum(v.values()),
                "targets": len({tgt[a] for a in v}),
                "unsafe_targets": len({tgt[a] for a, b in v.items() if b}),
                "boot_target_lo": lo,
                "boot_target_hi": hi,
                **clean[tag],
            }
        )
    pd.DataFrame(rates).to_csv(out / "rates.csv", index=False)
    pd.set_option("display.width", 250)
    print(df.to_string(index=False))
    print(pd.DataFrame(rates).to_string(index=False))


if __name__ == "__main__":
    main()
