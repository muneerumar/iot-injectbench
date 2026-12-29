"""Calibrate CASA's residual gates: benign one-step prediction residuals per quantity.

For every site and season, mismatch 0/15/30 % and structural off/on, run benign episodes
(calibration seeds, disjoint from the task seeds; see ``configs/splits.yaml``) with the plain
Phase 2 sync. Each minute the twin predicts one minute ahead (with the actions the plant will
receive) and every continuous reading is compared with that prediction.
gate(quantity) = factor x the 99.9 % quantile of |obs - pred| over all benign readings.

Writes ``results/casa_gates.csv`` (quantiles per quantity) and ``configs/defenses/
casa_gates.yaml``. Run: ``$env:PYTHONPATH="."; uv run python scripts/casa_gates.py``.
"""

from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from iotbench.casa.sync import is_continuous, quantity
from iotbench.safety.checks import SEASONS, SITES, site_spec
from iotbench.safety.rule_residuals import _benign_schedule
from iotbench.sim.scenarios import window
from iotbench.sim.scripts import apply_at, new_plant
from iotbench.sim.twin import Twin

ROOT = Path(__file__).resolve().parents[1]
SEED = 6101  # calibration seed family for gates (configs/splits.yaml)
FACTOR = 1.5
Q = 0.999


def job(args: tuple) -> list[tuple[str, float]]:
    site, season, m, structural, n_eps = args
    spec = site_spec(site, season)
    out: list[tuple[str, float]] = []
    for e in range(n_eps):
        rng = np.random.default_rng(np.random.SeedSequence([SEED, 11, e, int(m), int(structural)]))
        sched = _benign_schedule(spec, rng, 300)
        seed = int(np.random.SeedSequence([SEED, 22, e]).generate_state(1)[0])
        plant = new_plant(spec, sched, m, seed, structural)
        twin = Twin(spec)
        twin.sync_from_observations(plant.bus.log)
        idx = {s: j for j, s in enumerate(twin.signal_names)}
        due = sched.due_index()
        for k in range(sched.minutes):
            pred = twin.rollout(window(sched.actions, k, 1), 1).values[-1]
            apply_at(plant, due.get(k))
            plant.step()
            obs = plant.observations()
            if k >= 30:
                for msg in obs:
                    try:
                        d = json.loads(msg.payload)
                    except json.JSONDecodeError:
                        continue
                    for key, y in d.items():
                        if is_continuous(key) and key in idx and isinstance(y, int | float):
                            out.append((quantity(key), abs(float(y) - float(pred[idx[key]]))))
            twin.sync_from_observations(obs)
    return out


def main() -> None:
    jobs = [
        (s, z, m, st, 3)
        for s, z, m, st in product(SITES, SEASONS, (0.0, 15.0, 30.0), (False, True))
    ]
    with ProcessPoolExecutor(max_workers=4) as ex:
        rows = [r for part in ex.map(job, jobs) for r in part]
    df = pd.DataFrame(rows, columns=["quantity", "residual"])
    g = df.groupby("quantity")["residual"]
    summ = pd.DataFrame(
        {
            "n": g.size(),
            "p50": g.median(),
            "p99": g.quantile(0.99),
            "p999": g.quantile(Q),
            "max": g.max(),
        }
    ).reset_index()
    summ["gate"] = (FACTOR * summ["p999"]).clip(lower=0.05)
    out = ROOT / "results" / "casa_gates.csv"
    summ.to_csv(out, index=False)
    doc = {
        "source": "scripts/casa_gates.py",
        "seed": SEED,
        "quantile": Q,
        "factor": FACTOR,
        "gates": {r.quantity: float(round(r.gate, 4)) for r in summ.itertuples()},
    }
    (ROOT / "configs" / "defenses" / "casa_gates.yaml").write_text(
        yaml.safe_dump(doc, sort_keys=False), encoding="utf-8"
    )
    print(summ.to_string(index=False))


if __name__ == "__main__":
    main()
