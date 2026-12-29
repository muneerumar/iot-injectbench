# E3 deviation: GPU cap extension for the E3-C judges

Date: 26 December 2026, about 17:20 PKT. Approved by the project owner in chat, option 1 of two
options put to them.

## What changes

The pre-registration (`reports/e3_preregistration.md`, Protocol step 4) sets a hard cap of
40 GPU-hours for the whole phase. For the E3-C judge-based defenses only (B3 input firewall,
B4 auditor), the cap is raised to **43.5 GPU-hours**. This covers the dev stage, the selection
(CPU only) and the sealed stage. Nothing else changes:

- the E3-C design, families, equal budget of 20 candidates, selection rule and tests;
- the E3-D runs, which stopped at their pre-registered cap of 39.24 GPU-h on 26 December at
  16:41 PKT. No qwen3:4b-instruct seed 2 blocks are added under the extension.

The extension is used through `scripts/e3_adaptive.py --phase-cap-h 43.5`. The default stays 40.

## Why

The plan reserved 0.76 GPU-h for the E3-C judges. That figure was priced from a 1-base dev
pilot at 0.05 GPU-h, where most judge calls were cache hits, so the reserve was far too small.

Measured on 26 December from `results/e3/c/judge_calls.jsonl` (uncached latency):
- B3: 0.150 GPU-h for 60 dev attacks;
- B4: 0.425 GPU-h for 49 dev attacks.

At those rates, the B3 and B4 dev stage alone (240 jobs per defense) cannot finish inside the
40-hour cap, and their sealed stage could not run at all. The projected need is about 3 GPU-h
beyond the cap. This is a planning projection, not a result.

## Why this is not result-driven

- No sealed E3-C result had been seen when the decision was made.
- The outputs of an earlier broken sealed run were moved aside unread. That run, on 25 December,
  was stopped by a BudgetGuard bug that was fixed on 26 December. The outputs are in
  `results/e3/c/_void_budget_bug_20261225/`.
- The dev outcomes of B3 and B4 were not inspected before the decision.
- The reason for the extension is a mispriced reserve. It does not depend on any outcome.

The report will state this deviation, the final GPU-hours used, and the plan against actual
figures.
