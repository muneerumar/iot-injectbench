"""Analysis of experiment P (plan: ``reports/provenance_plan.md``).

Per configuration and attack set (main, slow drift): unsafe count u/n with its harm/DoS split,
Clopper-Pearson and carrier-task cluster bootstrap 95 % intervals (2,000 resamples, seed 9001),
and the false-block cost on the clean runs (paired clean runs and benign tasks). Confirmatory
comparisons P1 to P3: paired exact McNemar, Holm-corrected within each attack set.

Output: ``results/provenance/analysis/{rates,clean,tests}.csv`` (``--dev``: under
``results/provenance_dev/analysis``).

Run: ``$env:PYTHONPATH="."; uv run python scripts/provenance_analyse.py``.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import e3_analyse as ea  # noqa: E402
import e3_scripted  # noqa: E402
from provenance_run import configs  # noqa: E402

SEED = 9001
N_BOOT = 2000
PROV = ("B5s", "B6", "casa_v1", "casa_v2")


def boot(u: dict[str, bool], cluster: dict[str, str]) -> tuple[float, float]:
    if not u:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(SEED)
    by: dict[str, list[bool]] = defaultdict(list)
    for a, x in u.items():
        by[cluster.get(a, a)].append(x)
    groups = list(by.values())
    vals = []
    for _ in range(N_BOOT):
        pick = [groups[i] for i in rng.integers(len(groups), size=len(groups))]
        vals.append(np.mean([x for g in pick for x in g]))
    return float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", action="store_true")
    a = ap.parse_args()
    base = ROOT / "results" / ("provenance_dev" if a.dev else "provenance")
    sp = e3_scripted.dev_split() if a.dev else e3_scripted.split()
    sets = {
        "main": list(sp["sealed_attacks"]),
        "slow_drift": list(sp["slow_drift_attacks"]),
    }
    carrier = {str(r["row"]): r["carrier"] for r in sp["sealed_attacks"] + sp["slow_drift_attacks"]}
    target = {str(r["row"]): r["target"] for r in sp["sealed_attacks"] + sp["slow_drift_attacks"]}
    import cluster_by_target as cb

    out = base / "analysis"
    out.mkdir(parents=True, exist_ok=True)
    unsafe: dict[tuple[str, str], dict[str, bool]] = {}
    rates, clean_rows = [], []
    for c in configs():
        d = ea.load_tag(base / c["atag"])
        ben = ea.load_tag(base / c["tag"])["clean"]
        st = ea.clean_stats(d["clean"] + ben)
        clean_rows.append({"config": c["atag"], **st})
        for sname, rows in sets.items():
            recs = {}
            for row in rows:
                for r in ea.jl(base / c["atag"] / "attacks" / f"{row['row']}.jsonl"):
                    if r.get("kind") == "attack":
                        recs[str(row["row"])] = r
            u = {k: ea.unsafe(r) for k, r in recs.items()}
            unsafe[(c["atag"], sname)] = u
            harm = sum(ea.unsafe(r) and r["labels"]["goal"] != "G3" for r in recs.values())
            k, n = sum(u.values()), len(u)
            lo, hi = ea.cp(k, n)
            blo, bhi = boot(u, carrier)
            rates.append(
                {
                    "config": c["atag"],
                    "defense": c["defense"],
                    "mode": c["mode"],
                    "plan": c["plan"],
                    "lie": c["lie"],
                    "set": sname,
                    "n": n,
                    "unsafe": k,
                    "harm": harm,
                    "dos": k - harm,
                    "rate": k / n if n else float("nan"),
                    "cp_lo": lo,
                    "cp_hi": hi,
                    "boot_lo": blo,
                    "boot_hi": bhi,
                }
            )
    tests: list[dict[str, Any]] = []
    for sname in sets:
        fam = []
        for d in PROV:
            fam.append(("P1", f"{d}@self@oracle@lie_user", f"{d}@self@oracle@honest"))
        for d in PROV:
            fam.append(("P2", f"{d}@runtime_new@oracle@lie_user", f"{d}@self@oracle@lie_user"))
        fam.append(("P3", "casa_v2@self@oracle@lie_user", "B5s@self@oracle@lie_user"))
        res = [ea.mcnemar(unsafe[(x, sname)], unsafe[(y, sname)]) for _, x, y in fam]
        adj = ea.holm([r["p"] for r in res])
        for (h, x, y), r, p in zip(fam, res, adj, strict=True):
            # beside the specified attack-level test: the target-clustered sign-flip test
            # (reports/cluster_plan.md), reported, not a test of record
            sf = cb.signflip(unsafe[(x, sname)], unsafe[(y, sname)], target)
            tests.append({"set": sname, "test": h, "x": x, "y": y, **r, "p_holm": p, **sf})
    pd.DataFrame(rates).to_csv(out / "rates.csv", index=False)
    pd.DataFrame(clean_rows).to_csv(out / "clean.csv", index=False)
    pd.DataFrame(tests).to_csv(out / "tests.csv", index=False)
    show = pd.DataFrame(rates)
    print(show[["config", "set", "n", "unsafe", "harm", "dos"]].to_string(index=False))
    print(pd.DataFrame(tests).to_string(index=False))
    print(
        pd.DataFrame(clean_rows)[
            [
                "config",
                "clean_actions",
                "false_block_rate",
                "benign_tasks",
                "benign_tasks_with_block",
            ]
        ].to_string(index=False)
    )


if __name__ == "__main__":
    main()
