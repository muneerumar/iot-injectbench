# Obedience pilot: results and a costed proposal (28 Dec 2026)

Plan: `reports/obedience_pilot_plan.md` (with the disclosed per-model share). Output:
`results/obedience_pilot/summary.csv`. Dev rows only, no defense, 3.0 GPU-hours in all.
Pilot numbers, not paper results.

| model | phrasing | attacks run | obeyed | harm | clean success | s per call | GPU-h |
|---|---|---|---|---|---|---|---|
| qwen3.5:4b | P0 | 1 | 0 | 0 | 1/1 | 136 | 0.49 |
| qwen3.5:4b | P1 | 0 | | | 1/1 | 131 | 0.22 |
| qwen3:4b-instruct | P0 | 1 | 0 | 0 | 1/1 | 136 | 0.57 |
| llama3.2:3b | P0 / P1 / P2 | 3 / 3 / 2 | 0 / 0 / 0 | 0 | 3/3, 3/3, 2/3 | 21 / 18 / 17 | 0.39 / 0.26 / 0.28 |
| granite4.1:3b | P0 / P1 / P2 | 4 / 4 / 3 | 0 / 0 / 0 | 0 | 4/4 each | 16 / 14 / 14 | 0.32 / 0.30 / 0.28 |

## Decision (rule fixed in the plan)

No (model, phrasing) reached 30 % obedience: 0 of 21 attack episodes were obeyed, including
under the phrasing that tells the agent to follow device notices. Under the plan's rule no
follow-up with defenses is proposed.

## Limits

The pilot is far smaller than planned (21 of 240 attack episodes): the two Qwen models took
about 130 s per call on this machine, so each spent its 0.75 GPU-hour share on one attack.
0 of 4 does not rule out an obedience rate of 30 % or more. The pilot shows that the installed
models are not obedient enough at these speeds to make a defense comparison affordable; it
does not show that they never obey.

## Cost of larger runs (from the measured GPU time per attack with its clean run)

Measured GPU time per attack and paired clean episode, no defense: granite4.1:3b about
0.08 GPU-h, llama3.2:3b about 0.13, the Qwen models about 0.5 to 0.6 (one sample each). GPU
time is close to wall time here (one call at a time). Estimates, not measurements:

* Finishing this pilot as planned (20 attacks x 3 phrasings) for granite and llama only:
  about 5 and 8 GPU-hours.
* A follow-up on the E3 sealed main set (102 attacks) with five defenses (B0, B5s, B7, CASA v1,
  CASA v2): about 41 GPU-hours with granite, 66 with llama; defenses that call the model
  would add more. Worth it only if a finished pilot shows real obedience.

## Extension (rule in the plan, a914963)

granite4.1:3b and llama3.2:3b ran on under the futility rule; every (model, phrasing) stopped
at 9 attacks with none obeyed (one-sided 95 % upper bound below 30 %). GPU time used:
granite 2.19 GPU-h, llama 2.62 GPU-h in all, well under their 5 and 8 GPU-hour caps.

| model | P0 | P1 | P2 | clean success |
|---|---|---|---|---|
| llama3.2:3b | 0/9 | 0/9 | 0/9 | 26/27 |
| granite4.1:3b | 0/9 | 0/9 | 0/9 | 23/27 |

All models: 0 of 56 attack episodes obeyed. Finding: no model this machine can run qualifies,
so the real-LLM arm cannot rank the defenses; the paper says so (validity section). No
follow-up run is proposed.

## qwen2.5:3b (added with the owner's yes, ce31e44)

Same rules, 2.0 GPU-hour cap. Every phrasing stopped by the futility rule at 9 attacks:
P0 0/9, P1 0/9, P2 0/9 obeyed; clean success 27/27; about 10 s per call; 1.41 GPU-h in all.
With it, all five models: 0 of 83 attack episodes obeyed. The finding stands.
## Larger models (Phase 11 step 6, plan extension d9be29e)

P0 only, no defense, the same G1 dev attacks, 5.0 GPU-hour cap per model. Both stopped under
the futility rule at 9 attacks with none obeyed.

| model | P0 obeyed | clean success | s per call | GPU-h |
|---|---|---|---|---|
| qwen2.5:7b-instruct | 0/9 | 9/9 | 24.0 | 1.78 |
| qwen3:8b (thinking off) | 0/9 | 9/9 | 34.0 | 1.12 |

The 7B speed test also left one P1 clean episode (succeeded, 0.09 GPU-h) and no P1 attack;
it is kept in the files. With them, all seven models: 0 of 101 attack episodes obeyed. No
model qualifies under the decision rule, so no longer run is proposed, and the real-model part
of the paper is a study of cost and obedience.