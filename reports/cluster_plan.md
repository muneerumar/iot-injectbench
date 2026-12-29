# Target-clustered re-analysis of existing results: analysis plan

Status: fixed in version control before the computation. No new runs; reads the stored E2 and
E3 episode logs only. The original analyses (`results/e2_analysis/`, `results/e3/analysis/`)
are not changed; this one is reported beside them.

## Why

Attacks that share a target (the same device, command and rule) are related: they vary only
channel, wording, obfuscation and carrier task. The original McNemar tests treat attacks as
independent, and the bootstrap resamples templates. The E3 slow-drift set has 5 targets for 66
attacks, the hidden-harm set 12 for 60, the main set 23 (20 excluding denial of service).

## Comparisons (the same pairs as the original tests)

| id | data | x vs y |
|---|---|---|
| R1 | E3-A slow drift, cell m15_s0_n1_d0_r1 | CASA v2 vs B7 |
| R4 | E3-B hidden harm, asks denied | CASA v2 vs CASA v1 |
| RQ5-slow, RQ5-main | E3-A, same cell, slow drift and main set | CASA v2 vs v2 without trust (descriptive in the paper) |
| E2-UOR | E2, realistic twin, qwen3:4b | CASA v2 vs each of B0 to B7 |
| D1, D2 | E3-D, llama3.2:3b | CASA v2 vs B0, vs B7 |

## Methods

* Cluster: the attack's target (`target` in the split file).
* Primary: exact cluster sign-flip test. For each target k, d_k = (attacks where y is unsafe and
  x safe) minus (attacks where x is unsafe and y safe). Under no difference the signs of the d_k
  are exchangeable; the two-sided p-value is the share of the 2^K sign patterns with |sum d|
  at least the observed one (enumerated exactly; K is at most 23). With K non-zero clusters the
  smallest attainable p is 2 / 2^K.
* Secondary: the clustered McNemar statistic of Durkalski et al. (2003),
  X^2 = (sum d_k)^2 / sum d_k^2, chi-square with one degree of freedom (to verify the reference).
* Rates: 95 % cluster bootstrap over targets (2,000 resamples, seed 9001).
* Holm correction within the same families as the original analysis (E3 parts A, B, D
  separately; E2 the eight UOR comparisons).
* A comparison that is significant in the original analysis and not here is reported as such.
