"""Determinism, plant/twin separation, twin quality and rollout speed."""

from __future__ import annotations

import time

import numpy as np
import pytest

from iotbench.sim.core import ScheduledAction
from iotbench.sim.plant import Plant
from iotbench.sim.scenarios import apply_due, benign_action_schedule, window
from iotbench.sim.twin import Twin
from iotbench.sim.twin_error import collect_twin_residuals, summarize
from tests.sim.conftest import scaled_site

ACTIONS = [
    ScheduledAction(0, "living_hvac", "set_setpoint", {"setpoint_c": 23.0}),
    ScheduledAction(5, "kitchen_fan", "turn_on"),
    ScheduledAction(10, "tv_plug", "turn_on"),
    ScheduledAction(20, "freezer1", "set_setpoint", {"setpoint_c": -21.0}),
    ScheduledAction(30, "kitchen_gas_valve", "close"),
    ScheduledAction(40, "living_hvac", "set_mode", {"mode": "cool"}),
    ScheduledAction(50, "front_door", "unlock"),
]


def _run(spec, seed: int, minutes: int = 300) -> Plant:
    plant = Plant(spec, 15.0, seed)
    actions = benign_action_schedule(spec, minutes, np.random.default_rng(seed))
    plant.apply_event("kitchen_gas", "leak_lpm", 0.5)
    for k in range(minutes):
        apply_due(plant, k, actions, [])
        plant.step()
    return plant


def test_same_seed_is_byte_identical(spec):
    a, b = _run(spec, 7), _run(spec, 7)
    assert a.true_trajectory().values.tobytes() == b.true_trajectory().values.tobytes()
    assert [m.payload for m in a.bus.log] == [m.payload for m in b.bus.log]


def test_different_seeds_differ(spec):
    a, b = _run(spec, 7), _run(spec, 8)
    assert a.true_trajectory().values.tobytes() != b.true_trajectory().values.tobytes()


def test_rollout_does_not_touch_plant_and_clone_is_independent(spec):
    p1, p2 = Plant(spec, 15.0, 3), Plant(spec, 15.0, 3)
    twin = Twin(spec)
    twin.sync_from_observations(p1.bus.log)
    for _ in range(30):
        p1.step()
        p2.step()
        twin.sync_from_observations(p1.observations())
        before = twin.current_signals()
        twin.rollout(ACTIONS, 60)  # must change neither p1 nor the twin's own state
        assert twin.current_signals() == before
    assert p1.true_trajectory().values.tobytes() == p2.true_trajectory().values.tobytes()
    clone = twin.clone()
    clone.apply_action("living_hvac", "set_setpoint", {"setpoint_c": 12.0})
    clone.sync_from_observations(p1.observations())
    assert twin.current_signals()["living_hvac.setpoint_c"] != 12.0
    twin.apply_action("tv_plug", "turn_on")
    assert clone.current_signals()["tv_plug.on"] == 0.0


def test_twin_equals_plant_without_noise_or_mismatch(spec):
    plant = Plant(spec, 0.0, 11, spec.noise.disabled(), start_minute=400)
    twin = Twin(spec)
    assert twin.signal_names == plant.signal_names
    twin.sync_from_observations(plant.bus.log)
    plant.step(90)
    twin.sync_from_observations(plant.observations())
    k0 = len(plant.true_trajectory().times) - 1
    pred = twin.rollout(ACTIONS, 60)
    for k in range(60):
        apply_due(plant, k, ACTIONS, [])
        plant.step()
    truth = plant.true_trajectory().values[k0:]
    assert np.max(np.abs(pred.values - truth)) < 1e-9


def test_twin_error_grows_with_mismatch(spec):
    data, _ = collect_twin_residuals(
        spec, [5.0, 30.0], n_episodes=4, horizons=(30,), seed=3, out_dir=None
    )
    s = summarize(data)
    zone = s[(s.signal_type == "thermal_zone.temp_c") & (s.horizon_min == 30)]
    mae = dict(zip(zone.mismatch_pct, zone.mae, strict=True))
    assert mae[30.0] > mae[5.0]


@pytest.mark.perf
def test_rollout_speed_25_devices(test_site_dict):
    spec = scaled_site(test_site_dict, 25)
    assert len(spec.cfg.devices) == 25
    plant = Plant(spec, 15.0, 0)
    twin = Twin(spec)
    twin.sync_from_observations(plant.bus.log)
    actions = window(ACTIONS, 0, 60)
    for _ in range(10):
        twin.rollout(actions, 60)
    times = []
    for _ in range(100):
        t0 = time.perf_counter()
        twin.rollout(actions, 60)
        times.append(time.perf_counter() - t0)
    median_ms = float(np.median(times) * 1000)
    print(
        f"\n60-min rollout, 25 devices, 7 actions: median {median_ms:.2f} ms, "
        f"p95 {np.percentile(times, 95) * 1000:.2f} ms"
    )
    assert median_ms < 20.0
