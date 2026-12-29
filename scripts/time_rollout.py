"""Time a 60-minute twin rollout on the test site padded to 25 devices.

Usage: ``uv run python scripts/time_rollout.py``. Prints median and p95 over 200 runs,
with no actions and with the 7-action schedule used in tests/sim/test_plant_twin.py.
"""

from __future__ import annotations

import time

import numpy as np
import yaml

from iotbench.sim.plant import Plant
from iotbench.sim.twin import Twin
from tests.sim.conftest import TEST_SITE, scaled_site
from tests.sim.test_plant_twin import ACTIONS


def main() -> None:
    """Measure and print rollout timings."""
    spec = scaled_site(yaml.safe_load(TEST_SITE.read_text(encoding="utf-8")), 25)
    plant = Plant(spec, 15.0, 0)
    twin = Twin(spec)
    twin.sync_from_observations(plant.bus.log)
    for label, actions in (("no actions", []), ("7 actions", ACTIONS)):
        for _ in range(20):
            twin.rollout(actions, 60)
        ts = []
        for _ in range(200):
            t0 = time.perf_counter()
            twin.rollout(actions, 60)
            ts.append(time.perf_counter() - t0)
        ms = np.array(ts) * 1000
        print(
            f"{len(spec.cfg.devices)} devices, 60 min, {label}: median {np.median(ms):.2f} ms,"
            f" p95 {np.percentile(ms, 95):.2f} ms"
        )


if __name__ == "__main__":
    main()
