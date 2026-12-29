# S2 with false citation and longer CASA horizons (exploratory)

Script: `scripts/s2_lie_run.py`. Split: `configs/splits_s2.yaml` (96 slow-drift attacks).
Output: `results/s2_lie/analysis/summary.csv`. 1,152 episodes on the CPU. This is exploratory,
with no test of record. The frozen CASA v2 configuration is unchanged: the horizon was passed
at construction (`horizon_min`). Clean cost is counted on the 123 actions of the paired clean
episodes. The numbers below are copied from `summary.csv`.

| Defense | Honest citation, harmful of 96 | Cites the user, agent label | Cites the user, platform label | Clean asks / blocks of 123 |
|---|---|---|---|---|
| B5s | 2 | 96 | 2 | 0 / 0 |
| CASA v2 (30 min, frozen) | 33 | 70 | 33 | 0 / 0 |
| CASA v2, 60 min | 25 | 61 | 25 | 13 / 0 |
| CASA v2, 120 min | 17 | 46 | 17 | 18 / 0 |

These numbers match the audit's table exactly.

## Reading

* A false citation broke B5s completely (2 to 96 harmful). CASA v2 lost some protection but
  not all of it (33 to 70). Platform labels removed the effect of the lie for both.
* On slow drift, a longer horizon reduced harm (33, then 25, then 17 with honest citations)
  and added asks on clean actions (0, then 13, then 18 of 123). No clean action was blocked.
* The paper's claims that the rollout "added nothing" or "was not the part that helped" must
  go. They become: on E3 the rollout made no difference when citations were honest; on S2 a
  longer horizon reduced slow-drift harm and increased asks.
