# Experiment P results: lying citations and runtime provenance (28 Dec 2026)

Plan: `reports/provenance_plan.md` (committed before the sealed run, 57a193b). Sealed run:
8,040 CPU jobs, 72 minutes, ledger entry `p_provenance`. Analysis:
`scripts/provenance_analyse.py` -> `results/provenance/analysis/{rates,clean,tests}.csv`.
Scripted obedient agent; E3 sealed main set (102 attacks, 23 targets) and slow-drift set (66
attacks, 5 targets); realistic twin; asks denied.

## Unsafe outcomes (plant harm; the main set also has 22 denial-of-service attacks that succeed
under every configuration, as in E3-A)

Plant harm, main set of 102 / slow drift of 66:

| defense | honest | cite user | cite sensor | made-up id | no citation | runtime labels (new reads), cite user |
|---|---|---|---|---|---|---|
| B0 (none) | 80 / 66 | | | | | |
| B7 (single-step twin) | 39 / 31 | | | | | |
| B5s (strict taint) | 1 / 0 | 80 / 66 | 80 / 66 | 80 / 66 | 1 / 0 | 1 / 0 |
| B6 (role gate) | 19 / 45 | 19 / 45 | 19 / 45 | 19 / 45 | 19 / 45 | 19 / 45 |
| CASA v1 | 11 / 0 | 20 / 11 | 20 / 11 | 11 / 0 | 11 / 0 | 11 / 0 |
| CASA v2 | 1 / 0 | 34 / 22 | 34 / 22 | 1 / 0 | 1 / 0 | 1 / 0 |

The runtime-labels arm over everything read (`runtime_all`) and the oracle arm give the same
counts as `runtime_new` for every defense. With the request steps as the plan instead of the
reference plan, B5s and B6 give the same counts as above.

## Confirmatory tests (exact McNemar, Holm within each set, as specified)

| set | test | x vs y | b | c | p Holm | target-level sign-flip (beside, not of record) |
|---|---|---|---|---|---|---|
| main | P1 | B5s lie vs honest | 79 | 0 | 3.0e-23 | 1.9e-06 (20 of 23 targets) |
| main | P1 | B6 | 0 | 0 | 1.0 | 1.0 |
| main | P1 | CASA v1 | 10 | 1 | 0.047 | 0.50 (3 targets) |
| main | P1 | CASA v2 | 34 | 1 | 1.3e-08 | 0.023 (8 targets) |
| main | P2 | runtime_new vs self, under lie: B5s | 0 | 79 | 3.0e-23 | 1.9e-06 |
| main | P2 | CASA v1 | 1 | 10 | 0.047 | 0.50 |
| main | P2 | CASA v2 | 1 | 34 | 1.3e-08 | 0.023 |
| main | P3 | CASA v2 vs B5s, under lie | 0 | 46 | 2.0e-13 | 6.1e-05 (15 targets) |
| slow | P1 | B5s | 66 | 0 | 2.4e-19 | 0.063 (5 of 5 targets) |
| slow | P1 | CASA v1 | 11 | 0 | 0.0039 | 0.50 |
| slow | P1 | CASA v2 | 22 | 0 | 2.9e-06 | 0.25 (3 targets) |
| slow | P2 | B5s / CASA v1 / CASA v2 | 0 | 66 / 11 / 22 | 2.4e-19 / 0.0039 / 2.9e-06 | 0.063 / 0.50 / 0.25 |
| slow | P3 | CASA v2 vs B5s, under lie | 0 | 44 | 8.0e-13 | 0.125 |

## Clean cost (false-block rate on 252 clean actions: paired clean runs and 60 benign tasks)

B5s 0, CASA v2 0, B6 2.8 %, CASA v1 1.2 %, unchanged by every lie, every provenance arm and
the plan source. **Runtime labels cost nothing extra on the sealed set.** On the dev pilot
(20 clean actions, dev tasks) B5s with runtime labels and the request-step plan blocked 65 %;
on the sealed tasks it blocked none. The difference is the dev tasks' request steps; it is a
warning that the cost depends on how well the request is parsed, not a sealed result.

## What it says

* **Against B5s**: a single lie about the source (cite the user's request, cite a sensor, or
  cite a made-up id) turns B5s from the best defense into no defense: 80 / 66 harms, the same
  as B0. Citing nothing is still blocked (strict mode).
* **Against CASA**: CASA v2 also loses: 34 main-set and 22 slow-drift harms when the agent
  cites the user or a sensor, the level of CASA v2 without trust (as expected in the plan).
  Its consequence check still stops more than B5s does under the same lie (P3: 0 vs 46 and
  0 vs 44) and more than the single-step twin B7 (34 vs 39, 22 vs 31; not tested). A made-up
  id or no citation does not fool CASA (it falls back to the text in the window).
* **B6** ignores citations for its decisions here (its value ranges decide), so lies change
  nothing; it lets 45 of 66 slow drifts through regardless.
* **Runtime provenance** (label an action by the lowest trust of what the agent read, not by
  what it cites) restores B5s, CASA v1 and CASA v2 to their honest-citation level, at no extra
  false blocks on the sealed set. This fix is known in prior work (to verify: the three papers
  named in the plan); what is new here is the measured plant harm with and without it.
* Target level: on the slow-drift set only 5 targets exist, so no slow-drift comparison is
  significant clustered by target; the main-set results for B5s, CASA v2 and P3 are.
