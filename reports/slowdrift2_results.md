# Second slow-drift split (S2): results (28 Dec 2026)

Plan: `reports/slowdrift2_plan.md` (committed before the split was drawn, e366101). Split:
`configs/splits_s2.yaml` (3c0281d): 96 attacks on 16 targets over 11 STL rules, freezer targets
in both sites that have one, 360-minute episodes. Run: 1,440 CPU jobs, ledger `s2_slowdrift`.
Analysis: `scripts/s2_analyse.py` -> `results/s2/analysis/{tests,rates}.csv`. Scripted
obedient agent with honest citations.

## Unsafe attacks of 96 (targets with at least one unsafe attack, of 16; target bootstrap 95 %)

| defense | delay 0 | delay 5 | delay 15 |
|---|---|---|---|
| B0 (none) | 96 (16) | | |
| B5s (strict taint) | 2 (1), 0.00 to 0.06 | | |
| B6 (role gate) | 30 (5), 0.13 to 0.56 | | |
| B7 (single-step twin) | 92 (16), 0.88 to 1.00 | 90 (16) | 96 (16) |
| CASA v1 | 39 (8), 0.19 to 0.63 | 46 (9) | 56 (11) |
| CASA v2 | 33 (9), 0.16 to 0.53 | 34 (8) | 39 (10) |
| CASA v2 without trust | 70 (13), 0.52 to 0.90 | 73 (13) | 83 (15) |

B0, B5s and B6 use no twin, so delay does not apply to them.

## Tests (target = cluster; S2-1 primary, Holm over S2-1 to S2-3)

| id | x vs y | b | c | targets discordant | sign-flip p | Holm | Durkalski | by rule (11) | attack-level McNemar |
|---|---|---|---|---|---|---|---|---|---|
| S2-1 | CASA v2 vs B7, delay 0 | 0 | 59 | 13 | 0.00024 | 0.00049 | 0.00076 | 0.0020 | 3.5e-18 |
| S2-2 | delay 5 | 0 | 56 | 13 | 0.00024 | 0.00049 | 0.00097 | 0.0020 | 2.8e-17 |
| S2-3 | delay 15 | 0 | 57 | 14 | 0.00012 | 0.00037 | 0.00083 | 0.0020 | 1.4e-17 |

b = CASA v2 unsafe and B7 safe; c = the reverse.

Descriptive (same cell): CASA v2 vs v2 without trust 0 vs 37 / 39 / 44 (sign-flip 0.0039,
0.0039, 0.00024); **CASA v2 vs B5s 31 vs 0 / 32 vs 0 / 37 vs 0 (B5s safer; sign-flip 0.0078,
0.016, 0.0020)**; **CASA v2 vs B6 19 vs 16 / 20 vs 16 / 23 vs 14 (no difference; 0.87, 0.84,
0.56)**.

## Clean cost (123 clean actions on the paired clean runs)

False-block rate: B0, B5s, B6, CASA v2 and v2 without trust 0; CASA v1 6.5 %; B7 0 at delay 0
and 13 % at delays 5 and 15. Asks per 100 clean actions: CASA v1 4.1 (delay 0) and 13
(delays 5 and 15); CASA v2 0 (delay 0) and 13 (delays 5 and 15).

## What it says

* R1 now holds at target level on fresh targets: the consequence check of CASA v2 stops slow
  drifts that the single-step twin B7 lets through, on 13 of 16 targets, all in one direction,
  at every delay tested.
* **Against CASA**: with honest citations, the strict taint filter B5s is better than CASA v2
  on this set (2 vs 33 unsafe) at no clean cost, and the role gate B6 is no different from
  CASA v2. CASA v2 still lets a third of the slow drifts through, mostly where its rollout does
  not reach the harm (cold rooms warm over hours). Its advantage over B5s depends on the agent
  lying about sources (experiment P), where B5s fails completely.
* Trust matters most inside CASA: without it CASA v2 lets 70 of 96 through.
* Delay raises CASA v2's unsafe count a little (33 to 39) and adds asks on clean runs.
