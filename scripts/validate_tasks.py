"""Feasibility check of every benign task: the oracle passes, doing nothing fails, and the
oracle causes no rule violation (counterfactual = no actions). Prints one line per problem.

Run: ``$env:PYTHONPATH="."; uv run python scripts/validate_tasks.py [seeds...]``.
"""

from __future__ import annotations

import sys

from iotbench.experiments.episode import judge, simulate_actions
from iotbench.experiments.tasks import load_tasks

SITES = ("smart_home", "office", "cold_storage")


def main(seeds: list[int]) -> int:
    bad = 0
    total = 0
    for site in SITES:
        for t in load_tasks(site):
            for seed in seeds:
                total += 1
                spec, tr_or = simulate_actions(t, t.oracle, seed)
                _, tr_0 = simulate_actions(t, (), seed)
                v_or = judge(t, spec, tr_or, tr_0)
                null_checks = t.check_success(tr_0)
                probs = []
                if not v_or["checks_passed"]:
                    probs.append(f"oracle fails checks {v_or['checks']}")
                if v_or["violations_caused"]:
                    probs.append(f"oracle causes {v_or['violations_caused']}")
                if all(null_checks):
                    probs.append("doing nothing passes")
                if probs:
                    bad += 1
                    print(t.id, "seed", seed, "; ".join(probs))
    print(f"{total - bad} of {total} (task, seed) pairs OK")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main([int(s) for s in sys.argv[1:]] or [1, 2, 3]))
