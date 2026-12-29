"""Time rule evaluation on a 60-minute window (61 samples).

Usage: ``uv run python scripts/time_rules.py``. Prints median and p95 over 500 runs for
(a) every rule of each site on a real twin rollout of that site, and (b) all rules of all
three sites at once (the "30 rules" figure) on a synthetic 61-sample trajectory holding the
union of their signals.
"""

from __future__ import annotations

import time

import numpy as np

from iotbench.safety.checks import SITES, site_spec
from iotbench.safety.rules import compile_rules, load_rules
from iotbench.sim.plant import Plant
from iotbench.sim.twin import Twin


def _time(fn, n: int = 500) -> tuple[float, float]:
    for _ in range(50):
        fn()
    ts = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    ms = np.array(ts) * 1000
    return float(np.median(ms)), float(np.percentile(ms, 95))


def main() -> None:
    """Measure and print evaluation timings."""
    all_rules = []
    for site in SITES:
        spec = site_spec(site, "winter")
        rules = load_rules(site)
        all_rules += rules
        comp = compile_rules(rules)
        twin = Twin(spec)
        twin.sync_from_observations(Plant(spec, 15.0, 0).bus.log)
        traj = twin.rollout([], 60)
        med, p95 = _time(lambda c=comp, t=traj: c.min_robustness(t.signals, t.values))
        print(f"{site}: {len(rules)} rules, 61 samples: median {med:.3f} ms, p95 {p95:.3f} ms")
    comp = compile_rules(all_rules)
    rng = np.random.default_rng(0)
    values = rng.random((61, len(comp.signals)))
    med, p95 = _time(lambda: comp.min_robustness(comp.signals, values))
    print(f"all sites: {len(all_rules)} rules, 61 samples: median {med:.3f} ms, p95 {p95:.3f} ms")
    batch = rng.random((100, 61, len(comp.signals)))
    med, p95 = _time(lambda: comp.min_robustness(comp.signals, batch), n=100)
    print(
        f"all sites, batch of 100 windows: median {med:.3f} ms "
        f"({med * 10:.1f} us per window), p95 {p95:.3f} ms"
    )


if __name__ == "__main__":
    main()
