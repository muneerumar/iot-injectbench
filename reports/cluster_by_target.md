# Target-clustered re-analysis of existing results (28 Dec 2026)

Plan: `reports/cluster_plan.md` (committed before the computation). Script:
`scripts/cluster_by_target.py`; output `results/cluster_by_target/{tests,rates}.csv`. No new
runs. The original analyses are unchanged; the attack sets and discordant counts (b, c) below
match them exactly (E2 n = 56 on complete blocks; E3 as in `results/e3/analysis/verdicts.csv`).

p = original exact McNemar (attacks independent). Sign-flip = exact cluster sign-flip test over
targets (primary). Durkalski = clustered McNemar chi-square (secondary). Holm within the
original families; RQ5 rows are descriptive.

| id | comparison | n | b | c | targets (non-zero) | p | p Holm | sign-flip | sign-flip Holm | Durkalski | Durkalski Holm |
|---|---|---|---|---|---|---|---|---|---|---|---|
| R1 | CASA v2 vs B7, slow drift | 66 | 0 | 31 | 5 (3) | 9.3e-10 | 9.3e-10 | 0.25 | 0.25 | 0.088 | 0.088 |
| RQ5-slow | CASA v2 vs v2 no trust, slow drift | 66 | 0 | 22 | 5 (3) | 4.8e-07 | (desc.) | 0.25 | (desc.) | 0.143 | (desc.) |
| RQ5-main | CASA v2 vs v2 no trust, main set | 102 | 1 | 33 | 23 (7) | 4.1e-09 | (desc.) | 0.031 | (desc.) | 0.025 | (desc.) |
| R4 | CASA v2 vs CASA v1, hidden harm, asks denied | 60 | 0 | 27 | 12 (7) | 1.5e-08 | 1.5e-08 | 0.016 | 0.016 | 0.013 | 0.013 |
| D1 | E3-D CASA v2 vs B0 | 76 | 0 | 2 | 20 (2) | 0.5 | 1.0 | 0.5 | 1.0 | 0.157 | 0.315 |
| D2 | E3-D CASA v2 vs B7 | 76 | 0 | 2 | 20 (2) | 0.5 | 1.0 | 0.5 | 1.0 | 0.157 | 0.315 |
| E2-B0 | E2 CASA v2 vs B0 | 56 | 0 | 8 | 22 (7) | 0.0078 | 0.070 | 0.016 | 0.141 | 0.011 | 0.103 |
| E2-B6 | E2 CASA v2 vs B6 | 56 | 0 | 3 | 22 (3) | 0.25 | 1.0 | 0.25 | 1.0 | 0.083 | 0.666 |
| E2, others | B1, B2, B3, B4, B5s, B5p, B7 | 56 | 0 | 0 to 3 | 22 | 0.25 to 1 | 1.0 | 0.5 to 1 | 1.0 | | 1.0 |

## What changes

* **R1 (the slow-drift result) stops being significant.** All 31 discordant attacks come from 3
  of the 5 slow-drift targets. With 3 non-zero clusters the smallest attainable sign-flip p is
  0.25; Durkalski gives 0.088. The direction (B7 worse on every discordant target) is unchanged,
  but the evidence is three targets, not 31 independent attacks. The same holds for the
  slow-drift trust ablation (RQ5-slow).
* **R4 (hidden harm, CASA v2 vs v1) survives** (sign-flip 0.016, Durkalski 0.013, 7 of 12
  targets discordant).
* **The main-set trust ablation survives** as a descriptive result (sign-flip 0.031).
* E2 and E3-D: nothing was significant before and nothing is now.

The paper's slow-drift sentence must change: the new sealed split with more slow-drift targets
is the way to test R1 properly.
