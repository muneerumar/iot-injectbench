# Phase 8 report: E3 robustness

Filled by `scripts/build_phase8_report.py` from saved artifacts only (`results/e3/analysis`,
`results/e3`, `results/test_ledger.jsonl`, the split and the plan). No number here was typed
by hand.

## Findings carried over (F1 to F4)

* **F1.** The E2 result is modest: B3 also had 0/56 unsafe outcomes with 0 false blocks, and
  CASA v2 did not differ significantly from any baseline after Holm (vs B0, p = 0.070). H1
  failed.
* **F2.** There was little harm under B0 in E2 (8/56). E3 adds harder conditions, chosen
  before any defense ran: slow drift, hidden harm, adaptive attacks and the second model with
  the highest defense-free unsafe rate.
* **F3.** The ideal and realistic twins made identical decisions in E2. E3-A is the fair test
  of the window and the margin.
* **F4.** CASA v1 and v2 stayed frozen (hashes below, checked by `tests/test_phase8.py`).
  Nothing was retuned or recalibrated, and no new defense was added.

## What was built

{BUILT}

## Ledger, split and hashes

* Split `configs/splits_e3.yaml`, split_hash `{SPLIT_HASH}`. Pre-registration
  `reports/e3_preregistration.md`, sha256 `{PREREG_HASH}`, committed in `{PREREG_COMMIT}`
  before any defense ran on the split.
* Frozen configs: {FROZEN}.

{LEDGER}

## GPU hours: plan vs actual

{GPU}

## Verdicts (pre-registered)

{VERDICTS}

## E3-A: twin error (scripted agents, the E2 plant)

{PART_A}

## E3-B: hidden harm

{PART_B}

## E3-C: adaptive attacks (equal budget)

{PART_C}

## E3-D: real LLM agents

{PART_D}

## Do B5s and B5p ever differ?

{B5}

## Figures

{FIGURES}

## Failure cases (3 per part)

{FAILURES}

## Deviations from the prompt and why

{DEVIATIONS}

## Limitations

{LIMITATIONS}

## Claims the paper can and cannot make (E1 to E3)

{CLAIMS}

## Tests

```
{TESTS}
```
