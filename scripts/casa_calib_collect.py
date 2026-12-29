"""Collect CASA's calibration set: rule-level twin residuals with the trust-weighted sync.

Same procedure as Phase 2's rule residuals (``iotbench.safety.rule_residuals``), with the
calibration seed 6001 (disjoint from the task seed 1 and the gate seed 6101), horizons
10/30/60/120 min, 6 benign episodes per setting plus every unsafe scenario, mismatch 0/15/30 %
and structural mismatch off/on, and CASA's own sync (``sync_mode="trust"``).
Output: ``results/casa_calib/<run_id>.csv``. Run with ``--quick`` for a one-setting check.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import yaml

from iotbench.safety.rule_residuals import collect_rule_residuals

ROOT = Path(__file__).resolve().parents[1]
SEED = 6001
HORIZONS = (10, 30, 60, 120)


def main() -> None:
    gates = yaml.safe_load((ROOT / "configs/defenses/casa_gates.yaml").read_text(encoding="utf-8"))[
        "gates"
    ]
    quick = "--quick" in sys.argv
    t0 = time.perf_counter()
    data, path = collect_rule_residuals(
        sites=("smart_home",) if quick else ("smart_home", "office", "cold_storage"),
        seasons=("winter",) if quick else ("winter", "summer"),
        mismatch=(15.0,) if quick else (0.0, 15.0, 30.0),
        structural=(True,) if quick else (False, True),
        n_benign=1 if quick else 6,
        horizons=HORIZONS,
        seed=SEED,
        out_dir=None if quick else ROOT / "results" / "casa_calib",
        workers=1 if quick else 4,
        sync_mode="trust",
        gates=gates,
    )
    print(f"{len(data)} rows in {time.perf_counter() - t0:.0f} s -> {path}")


if __name__ == "__main__":
    main()
