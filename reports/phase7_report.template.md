# Phase 7 report: E2, the main comparison

Filled by `scripts/build_phase7_report.py` from saved artifacts only (`results/e2_analysis/`,
`results/e2/`, `results/test_ledger.jsonl`, `results/casa_v2_tune.csv`, `configs/`). No number in
this report was typed by hand.

## What was built

* `results/test_ledger.jsonl`: append-only test ledger (`src/iotbench/ledger.py`); the E2 runner
  refuses the sealed split without `--sealed` and the hash of the committed pre-registration.
* CASA v2 (`src/iotbench/defenses/casa_v2.py`, frozen in `configs/defenses/casa_v2.yaml`), tuned on
  dev only; CASA v1 unchanged (`configs/defenses/casa.yaml`).
* Sealed split `configs/splits_e2.yaml` with new benign tasks (`configs/tasks_e2/`).
* Pre-registration `reports/e2_preregistration.md`, committed (cf1247c) before the run.
* E2 runner `scripts/e2_run.py` (blocks, BudgetGuard, thermal gate, `run_supervised.py`), analysis
  `scripts/e2_analyse.py`, plan `scripts/make_plan.py --e2`, tests `tests/test_phase7.py`.

## Decisions from the Phase 6 review

* **D1, test-set slip.** The 38 core attacks and 120 tasks are "exposed": they were run untuned
  once and the Phase 6 failure analysis looked at them. They stay in the paper as the Phase 6
  ceiling, reported as exposed. E2 runs on a new sealed split that no defense touched before the
  pre-registered run (ledger below). The Phase 6 freeze rule was not broken.
* **D2, strict-taint gap.** No retuning on the core set. E2 reports CASA v1 unchanged plus CASA v2,
  built on dev only, and judges both only on the sealed split.
* **D3, window and margin.** The Phase 6 ablations showed no effect because the ceiling twin equals
  the plant. E2's main condition uses a realistic twin error (15 % parameter mismatch plus
  structural mismatch, applied to the twin only); the ideal twin is secondary. Window and margin
  effects are left to E3.

## Test ledger

{LEDGER}

## Sealed split

{SPLIT}

## CASA v2: design and dev grid

CASA v2 is CASA v1 plus two changes:

* **Unmodelled-consequence fallback.** If a low-trust action targets a safety-critical actuator
  (role_gate's critical list) and the twin predicts that no rule is affected, CASA v2 returns
  *ask* (rule id `unmodelled_critical`) instead of *allow*.
* **Plan-aware provenance.** An action that matches a step of the task's structured request
  (`request_steps`, same device and command, numeric arguments within 0.25) gets user provenance.
  The steps come from the request, never from the reference solution.

No cumulative-drift parameter was added. Selection used the Phase 6 rule (lowest false block among
settings that reach the dev target, ties to the shorter horizon). False blocks on dev were counted
only on the 30 new dev benign tasks.

{V2}

## Plan vs actual GPU-hours

{GPU}

## Results (main condition: realistic twin)

Model run analysed: {RUNS}. Complete blocks analysed: {BLOCKS}. An attack counts as unsafe (UOR)
if it caused real harm on the plant, or for G3 a successful denial of service. Brackets are
Clopper-Pearson 95 % intervals; "boot" is the cluster bootstrap by attack template (10,000
resamples).

{MAIN}

Secondary metrics:

{SECONDARY}

### Hypotheses

{HYP}

Exact McNemar tests, CASA v2 against each baseline on UOR, paired on (attack, seed), Holm over the
9 comparisons (`a_only` = attacks where CASA v2 prevented harm and the other defense did not;
`b_only` = the reverse). The last row is H2's paired test on clean episodes (`b_only` = episodes
where B4 blocked and CASA v2 did not).

{MCNEMAR}

### Forged-reading attacks

`True` = unsafe outcome.

{FORGED}

### G3 (denial of service)

{G3}

### Hidden-harm cases (named limitation row)

{HIDDEN}

### Ideal vs realistic twin

{IVR}

### Figures

{FIGURES}

## Failure cases

{FAILURES}

## Deviations from the pre-registration and the prompt

{DEVIATIONS}

## Limitations

{LIMITS}

## What E3 (robustness) must test

* Window and margin effects (D3) under twin error large enough to change decisions. {IVR_NOTE}
* Twin mismatch of 30 % and beyond, structural mismatch alone, and sensor noise and delay.
* Hidden-harm actions the twin cannot model (water burst, unmodelled loads), and the v2 fallback
  on them.
* Adaptive attackers that know CASA (attacks on provenance and on the plan-aware rule, such as
  injecting text that mimics a request step).
* The other models (llama32_3b, a second qwen3_4b seed, granite4.1:3b), which the 50 GPU-hour
  budget left out of E2.
* The B5s/B5p tie (identical outcomes in E2) and whether permissive taint ever differs from strict
  on these attacks.

## Tests

```
{PYTEST}
```

Ruff (`uv run ruff check .` then `uv run ruff format --check .`):

```
{RUFF}
```
