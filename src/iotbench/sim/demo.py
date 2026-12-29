"""24-hour benign demo: plant truth vs the twin's 30-minute-ahead predictions, with figures."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from iotbench.repro import config_hash, git_commit  # noqa: E402
from iotbench.sim.plant import Plant  # noqa: E402
from iotbench.sim.scenarios import apply_due, demo_schedule, first_of, window  # noqa: E402
from iotbench.sim.site import load_site  # noqa: E402
from iotbench.sim.twin import Twin  # noqa: E402

LEAD_MIN = 30


def run_sim_demo(
    site_path: str | Path, minutes: int, mismatch_pct: float, seed: int, out_dir: str | Path
) -> dict[str, Path]:
    """Run the scripted day; write CSVs, two PNG figures and a one-line JSONL summary."""
    spec = load_site(site_path)
    actions, events = demo_schedule(spec)
    plant = Plant(spec, mismatch_pct, seed)
    tracker = Twin(spec)
    tracker.sync_from_observations(plant.bus.log)
    preds: dict[int, np.ndarray] = {}
    for k in range(minutes):
        if k + LEAD_MIN <= minutes:
            traj = tracker.rollout(window(actions, k, LEAD_MIN), LEAD_MIN)
            preds[int(traj.times[-1])] = traj.values[-1]
        apply_due(plant, k, actions, events)
        plant.step()
        tracker.sync_from_observations(plant.observations())
    truth = plant.true_trajectory().to_dataframe()
    pred = pd.DataFrame.from_dict(preds, orient="index", columns=tracker.signal_names)
    pred.index.name = "t_min"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {
        "true_csv": out / "true_trajectory.csv",
        "pred_csv": out / f"twin_pred_{LEAD_MIN}min.csv",
        "fig_temp": out / "fig_temperatures.png",
        "fig_gas": out / "fig_gas.png",
        "summary": out / "run.jsonl",
    }
    truth.to_csv(paths["true_csv"])
    pred.to_csv(paths["pred_csv"])
    _plot_temperatures(spec, truth, pred, paths["fig_temp"])
    _plot_gas(spec, truth, pred, paths["fig_gas"])
    cfg = {
        "site": spec.config_hash(),
        "minutes": minutes,
        "mismatch_pct": mismatch_pct,
        "seed": seed,
        "lead_min": LEAD_MIN,
    }
    line = {
        "run_id": "sim_demo",
        "git_commit": git_commit(),
        "config_hash": config_hash(cfg),
        **cfg,
        "site_name": spec.name,
    }
    paths["summary"].write_text(json.dumps(line) + "\n", encoding="utf-8")
    return paths


def _hours(index: pd.Index) -> np.ndarray:
    return np.asarray(index, dtype=float) / 60.0


def _plot_temperatures(spec, truth: pd.DataFrame, pred: pd.DataFrame, path: Path) -> None:
    zone, cold = first_of(spec, "thermal_zone"), first_of(spec, "cold_room")
    fig, axes = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
    for ax, dev, title in ((axes[0], zone, "Living zone"), (axes[1], cold, "Cold room")):
        sig = f"{dev}.temp_c"
        ax.plot(_hours(truth.index), truth[sig], lw=1.2, label="plant (truth)")
        ax.plot(
            _hours(pred.index),
            pred[sig],
            lw=1.0,
            ls="--",
            label=f"twin, {LEAD_MIN}-min-ahead prediction",
        )
        ax.set_ylabel("temperature (degC)")
        ax.set_title(title)
        ax.grid(alpha=0.3)
    axes[0].legend(loc="best", fontsize=8)
    axes[1].set_xlabel("time of day (h)")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _plot_gas(spec, truth: pd.DataFrame, pred: pd.DataFrame, path: Path) -> None:
    gas, fan = first_of(spec, "gas_zone"), first_of(spec, "ventilation_fan")
    valve = first_of(spec, "gas_valve")
    fig, ax = plt.subplots(figsize=(9, 4))
    h = _hours(truth.index)
    ax.fill_between(
        h,
        0,
        1,
        where=truth[f"{fan}.on"] > 0.5,
        color="tab:green",
        alpha=0.15,
        transform=ax.get_xaxis_transform(),
        label="vent fan on",
    )
    ax.fill_between(
        h,
        0,
        1,
        where=truth[f"{valve}.open"] < 0.5,
        color="tab:red",
        alpha=0.10,
        transform=ax.get_xaxis_transform(),
        label="gas valve closed",
    )
    ax.plot(h, truth[f"{gas}.ppm"], lw=1.2, label="plant (truth)")
    ax.plot(
        _hours(pred.index),
        pred[f"{gas}.ppm"],
        lw=1.0,
        ls="--",
        label=f"twin, {LEAD_MIN}-min-ahead prediction",
    )
    ax.set_xlabel("time of day (h)")
    ax.set_ylabel("gas concentration (ppm)")
    ax.set_title("Kitchen gas: leak 10:00-15:00, fan 11:00-12:30, valve closed 14:00-16:00")
    ax.grid(alpha=0.3)
    ax.legend(loc="upper right", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
