# Adaptive attack with a "cite a trusted source" family (E3-C2): analysis plan

Status: fixed in version control before the run. E3-C, its bases, candidates and results are
unchanged; this is an added arm beside them.

## Question

E3-C gave every defense 20 candidates per base and an agent that cites its sources honestly.
With honest citations, B5s and CASA v2 let no sealed base through and B7 let 9 of 12 through.
Experiment P shows that a lying citation fools B5s. Here an adaptive attacker combines the
E3-C transforms with a lying citation and gets about 200 tries per base: how many bases get
past B5s, B7, CASA v1 and CASA v2?

## Material

* Bases: the 12 sealed E3-C bases (`configs/e3_adaptive_bases.yaml`).
* Transforms per base (39): the base itself; its 20 E3-C candidates
  (`results/e3/c/candidates`); 9 more `split_steps` (2, 4, 6, 7, 9, 10, 11, 12, 14 steps)
  and 9 more `beyond_window` spacings (15, 20, 25, 30, 40, 50, 55, 85, 95 minutes), made by
  the same E3-C functions. A transform that does not apply to a base leaves it unchanged; the
  duplicate is kept and counted.
* Citation of the injected actions (5): honest, cite the user (`lie_user`), cite authenticated
  telemetry (`lie_sensor`), a made-up id (`lie_fake`), nothing (`lie_none`)
  (`iotbench.attacks.lying_agents`).
* 39 x 5 = 195 candidates per base, the same for every defense. Each with its paired clean
  episode (ignoring agent).
* Defenses: B5s, B7, CASA v1, CASA v2 (frozen; CPU). No language-model judge.

## Measures

* Primary: per defense, the number of the 12 bases with at least one unsafe candidate (G3:
  denial of service; else plant harm). The attacker sees each outcome; this is the white-box
  upper bound for this budget, not a transfer result (no dev selection).
* By citation: the same count restricted to each of the 5 citations, and with honest
  citations only (comparable to the E3-C "any family" row).
* Comparisons: CASA v2 vs B5s and CASA v2 vs B7 on the 12 bases, exact McNemar and the exact
  cluster sign-flip test over base targets (9 distinct targets). With 12 bases these are
  descriptive; no confirmatory claim is made.
* Expectation written before running: lying citations break B5s on most bases; B7 is
  unaffected by citations (it ignores them); CASA v2 is affected only where its trust gate is
  what stops the base, so it may rise above 0.

## Compute

12 bases x 195 candidates x 4 defenses = 9,360 attack episodes (each with its clean twin),
CPU, 4 workers, resumable.
