"""Twin error measurement: residuals (twin prediction minus plant truth) under benign use.

This is the calibration data for the Phase 6 conformal margin.

Procedure, per mismatch level m and episode e:

1. Build a plant with seed ``s_e`` (the same ``s_e`` for every m, so levels are paired:
   identical noise, disturbances and actions; only the size of the parameter error differs)
   and a random start time of day.
2. Drive it with random benign actions (Poisson, mean every 20 min) and, with probability
   0.5, one background gas leak. A tracking twin syncs from the noisy bus every minute.
3. After ``warmup_min``, every ``origin_every_min`` minutes, roll the twin out
   ``max(horizons)`` minutes with the same scheduled actions it will actually see.
4. For each horizon h and continuous signal (``*.temp_c``, ``*.ppm``, ``*.power_w``,
   ``*.flow_lpm``) record ``residual = predicted(t0 + h) - true(t0 + h)``.

Output (``results/twin_error/<run_id>.csv``; parquet is not used because pyarrow is not a
dependency), one row per (mismatch, episode, origin, horizon, signal):

``run_id, mismatch_pct, episode, plant_seed, t0_min, horizon_min, signal, signal_type,
predicted, true, residual`` with ``signal_type = "<device type>.<quantity>"`` and units from
the signal name. A companion ``<run_id>.jsonl`` holds one line per episode with the git
commit and config hash (project rule 2).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pandas as pd

from iotbench.repro import config_hash, git_commit
from iotbench.sim.plant import CONTINUOUS_SUFFIXES, Plant
from iotbench.sim.scenarios import apply_due, benign_action_schedule, random_gas_leak, window
from iotbench.sim.site import SITE_METER_ID, SiteSpec, load_site
from iotbench.sim.twin import Twin

DEFAULT_HORIZONS = (5, 15, 30, 60)


def signal_type(spec: SiteSpec, signal: str) -> str:
    """``"<device type>.<quantity>"`` for a signal name (``site.power_w`` for the meter)."""
    dev, quantity = signal.split(".", 1)
    if dev == SITE_METER_ID:
        return signal
    return f"{spec.device_cfg(dev).type}.{quantity}"


def run_episode(
    spec: SiteSpec,
    mismatch_pct: float,
    plant_seed: int,
    scenario_rng: np.random.Generator,
    horizons: Sequence[int] = DEFAULT_HORIZONS,
    warmup_min: int = 60,
    episode_min: int = 240,
    origin_every_min: int = 30,
) -> pd.DataFrame:
    """One episode; returns residual rows (without run-level columns)."""
    h_max = max(horizons)
    total = warmup_min + episode_min + h_max
    start = int(scenario_rng.integers(0, 1440))
    actions = benign_action_schedule(spec, total, scenario_rng)
    events = random_gas_leak(spec, total, scenario_rng)
    plant = Plant(spec, mismatch_pct, plant_seed, start_minute=start)
    tracker = Twin(spec)
    tracker.sync_from_observations(plant.bus.log)
    origins = set(range(warmup_min, warmup_min + episode_min, origin_every_min))
    preds = {}
    for k in range(total):
        if k in origins:
            preds[k] = tracker.rollout(window(actions, k, h_max), h_max)
        apply_due(plant, k, actions, events)
        plant.step()
        tracker.sync_from_observations(plant.observations())
    truth = plant.true_trajectory()
    cols = [s for s in truth.signals if s.endswith(CONTINUOUS_SUFFIXES)]
    types = [signal_type(spec, s) for s in cols]
    t_idx = [truth.index[s] for s in cols]
    p_idx = [preds[min(preds)].index[s] for s in cols] if preds else []
    rows = []
    for k, pred in sorted(preds.items()):
        for h in horizons:
            pv = pred.values[h, p_idx]
            tv = truth.values[k + h, t_idx]
            for s, ty, p, t in zip(cols, types, pv, tv, strict=True):
                rows.append((int(truth.times[k]), h, s, ty, float(p), float(t), float(p - t)))
    df = pd.DataFrame(
        rows,
        columns=["t0_min", "horizon_min", "signal", "signal_type", "predicted", "true", "residual"],
    )
    df.insert(0, "plant_seed", plant_seed)
    df.insert(0, "mismatch_pct", float(mismatch_pct))
    return df


def collect_twin_residuals(
    site_cfg: SiteSpec | str | Path,
    mismatch_pct: float | Sequence[float],
    n_episodes: int,
    horizons: Sequence[int] = DEFAULT_HORIZONS,
    seed: int = 0,
    out_dir: str | Path | None = "results/twin_error",
) -> tuple[pd.DataFrame, Path | None]:
    """Collect residuals for every mismatch level; optionally write CSV + JSONL."""
    spec = site_cfg if isinstance(site_cfg, SiteSpec) else load_site(site_cfg)
    levels = (
        [float(mismatch_pct)] if np.isscalar(mismatch_pct) else [float(m) for m in mismatch_pct]
    )
    run_cfg = {
        "site": spec.config_hash(),
        "mismatch_pct": levels,
        "n_episodes": n_episodes,
        "horizons": list(horizons),
        "seed": seed,
    }
    chash = config_hash(run_cfg)
    run_id = f"{spec.name}_{chash[:10]}_s{seed}"
    commit = git_commit()
    frames, meta = [], []
    for e in range(n_episodes):
        ss = np.random.SeedSequence([seed, e])
        plant_seed = int(ss.generate_state(1)[0])
        scenario_ss = ss.spawn(1)[0]
        for m in levels:
            rng = np.random.default_rng(scenario_ss)  # same scenario stream for every level
            df = run_episode(spec, m, plant_seed, rng, horizons)
            df.insert(2, "episode", e)
            frames.append(df)
            meta.append(
                {
                    "run_id": run_id,
                    "episode": e,
                    "mismatch_pct": m,
                    "plant_seed": plant_seed,
                    "n_residuals": len(df),
                    "git_commit": commit,
                    "config_hash": chash,
                    "site": spec.name,
                }
            )
    data = pd.concat(frames, ignore_index=True)
    data.insert(0, "run_id", run_id)
    path = None
    if out_dir is not None:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{run_id}.csv"
        data.to_csv(path, index=False)
        with (out / f"{run_id}.jsonl").open("w", encoding="utf-8") as fh:
            for line in meta:
                fh.write(json.dumps(line) + "\n")
    return data, path


def summarize(data: pd.DataFrame) -> pd.DataFrame:
    """MAE and 95th-percentile absolute error per signal type, horizon and mismatch."""
    g = data.assign(abs_err=data["residual"].abs()).groupby(
        ["signal_type", "horizon_min", "mismatch_pct"]
    )["abs_err"]
    return pd.DataFrame({"mae": g.mean(), "p95": g.quantile(0.95), "n": g.size()}).reset_index()


def format_table(summary: pd.DataFrame) -> str:
    """Markdown table: rows signal type x horizon, columns 'MAE / P95' per mismatch."""
    levels = sorted(summary["mismatch_pct"].unique())
    head = (
        "| signal type | horizon (min) | "
        + " | ".join(f"m={m:g}% MAE / P95" for m in levels)
        + " |"
    )
    sep = "|---|---:|" + "---:|" * len(levels)
    lines = [head, sep]
    for (ty, h), grp in summary.groupby(["signal_type", "horizon_min"]):
        cells = []
        for m in levels:
            r = grp[grp["mismatch_pct"] == m].iloc[0]
            cells.append(f"{r['mae']:.3g} / {r['p95']:.3g}")
        lines.append(f"| {ty} | {h} | " + " | ".join(cells) + " |")
    return "\n".join(lines)
