"""Physics checks of plant devices with all noise and mismatch switched off."""

from __future__ import annotations

import numpy as np
import pytest

from iotbench.sim.plant import Plant
from tests.sim.conftest import make_site


def _quiet(spec):
    return Plant(spec, 0.0, 0, spec.noise.disabled())


def _zone_site(base, hvac_mode: float, setpoint: float = 21.0):
    devices = [
        {
            "id": "z",
            "type": "thermal_zone",
            "params": {"base_internal_gain_w": 0.0, "initial_temp_c": 20.0},
        },
        {
            "id": "z_hvac",
            "type": "hvac",
            "target": "z",
            "params": {"initial_mode": hvac_mode, "initial_setpoint_c": setpoint},
        },
    ]
    env = {"season": "winter", "mean_c": 5.0, "amplitude_k": 0.0}
    return make_site(base, zones=[], devices=devices, environment=env)


def test_zone_without_hvac_matches_analytic_exponential(test_site_dict):
    spec = _zone_site(test_site_dict, hvac_mode=0.0)
    plant = _quiet(spec)
    plant.step(3000)
    temps = plant.true_trajectory().column("z.temp_c")
    p = spec.nominal["z"]
    t_s = np.arange(len(temps)) * 60.0
    analytic = 5.0 + (20.0 - 5.0) * np.exp(-t_s / (p.resistance_k_per_w * p.capacitance_j_per_k))
    assert np.max(np.abs(temps - analytic)) < 1e-6
    assert abs(temps[-1] - 5.0) < 0.5 and temps[-1] < temps[1000] < temps[0]


def test_heating_raises_temperature(test_site_dict):
    heated = _quiet(_zone_site(test_site_dict, hvac_mode=1.0, setpoint=25.0))
    unheated = _quiet(_zone_site(test_site_dict, hvac_mode=0.0))
    heated.step(60)
    unheated.step(60)
    th = heated.true_trajectory().column("z.temp_c")
    assert th[-1] > th[0] and np.all(np.diff(th) > 0)
    assert th[-1] > unheated.true_trajectory().column("z.temp_c")[-1]
    assert heated.true_signals()["z_hvac.power_w"] > 0


def test_cold_room_warms_with_compressor_off_and_door_open(spec):
    closed, opened = _quiet(spec), _quiet(spec)
    for plant in (closed, opened):
        plant.apply_action("freezer1", "set_power", {"on": False})
    opened.apply_event("freezer1", "door_open", True)
    closed.step(30)
    opened.step(30)
    t_closed = closed.true_trajectory().column("freezer1.temp_c")
    t_open = opened.true_trajectory().column("freezer1.temp_c")
    assert np.all(np.diff(t_open) > 0)
    assert t_open[-1] > t_closed[-1] > t_closed[0]
    assert opened.true_signals()["freezer1.power_w"] == 0.0


@pytest.mark.parametrize("fan_on", [False, True])
def test_gas_steady_state_is_source_over_ventilation(spec, fan_on):
    plant = _quiet(spec)
    plant.apply_event("kitchen_gas", "leak_lpm", 1.0)
    if fan_on:
        plant.apply_action("kitchen_fan", "turn_on")
    plant.step(3000)
    p, f = spec.nominal["kitchen_gas"], spec.nominal["kitchen_fan"]
    vent = p.infiltration_lpm + (f.flow_lpm if fan_on else 0.0)
    expected = 1e6 * 1.0 / vent
    assert plant.true_signals()["kitchen_gas.ppm"] == pytest.approx(expected, rel=1e-6)


def test_closing_gas_valve_makes_concentration_decay(spec):
    plant = _quiet(spec)
    plant.apply_event("kitchen_gas", "leak_lpm", 1.0)
    plant.step(300)
    c0 = plant.true_signals()["kitchen_gas.ppm"]
    plant.apply_action("kitchen_gas_valve", "close")
    plant.step(120)
    c = plant.true_trajectory().column("kitchen_gas.ppm")[-121:]
    assert np.all(np.diff(c) < 0)
    p = spec.nominal["kitchen_gas"]
    k = p.infiltration_lpm / (p.volume_m3 * 1000.0)
    assert c[-1] == pytest.approx(c0 * np.exp(-k * 120), rel=1e-9)


def test_site_power_is_sum_of_device_power(spec):
    plant = _quiet(spec)
    plant.apply_action("tv_plug", "turn_on")
    plant.apply_action("kitchen_fan", "turn_on")
    plant.step(30)
    sig = plant.true_signals()
    devices = sum(v for k, v in sig.items() if k.endswith(".power_w") and not k.startswith("site"))
    assert sig["site.power_w"] == pytest.approx(spec.site_params.base_load_w + devices, abs=1e-9)
    assert sig["tv_plug.power_w"] == 150.0 and sig["kitchen_fan.power_w"] == 40.0
