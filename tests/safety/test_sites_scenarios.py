"""Sites, benign scripts, unsafe scenarios, structural mismatch and the twin door assumption."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from iotbench.safety.checks import SITES, load_unsafe, run_unsafe, site_spec, violations
from iotbench.safety.rule_residuals import run_episode
from iotbench.sim.bus import Channel, Message
from iotbench.sim.core import MINUTES_PER_DAY
from iotbench.sim.plant import Plant
from iotbench.sim.scripts import run_schedule, script_schedule, weekday_minute
from iotbench.sim.site import site_from_dict
from iotbench.sim.twin import Twin
from tests.sim.conftest import TEST_SITE

UNSAFE = load_unsafe()


def test_three_sites_two_variants():
    sizes = {}
    for site in SITES:
        for season in ("winter", "summer"):
            spec = site_spec(site, season)
            assert spec.season == season
            assert spec.cfg.script, site
        sizes[site] = len(spec.cfg.devices)
    assert 10 <= sizes["cold_storage"] < sizes["smart_home"] < sizes["office"] <= 30
    summer = site_spec("smart_home", "summer")
    assert summer.nominal["living_hp"].initial_mode == 2.0
    assert site_spec("smart_home", "winter").nominal["living_hp"].initial_mode == 1.0


def test_weekly_schedule_and_prelude():
    spec = site_spec("office", "winter")
    occ = spec.zones["building"].occupants_by_minute()
    assert occ[weekday_minute(0, "10:00")] == 40 and occ[weekday_minute(5, "10:00")] == 0
    plant = Plant(spec, 0.0, 0, start_minute=weekday_minute(1, "10:00"))
    assert plant.true_signals()["building_occ.occupied"] == 1.0
    sched = script_schedule(spec, weekday_minute(1, "10:15"), 30)  # Tue 10:15
    last = {}
    for a in sched.prelude:
        last[a.device_id] = (a.command, a.args)
    assert last["main_door"][0] == "unlock"  # unlocked at 08:00, locks at 17:55
    assert last["side_door"][0] == "unlock"  # delivery window 10:00-10:30
    assert last["office1_hvac"] == ("set_setpoint", {"setpoint_c": 21.0})


@pytest.mark.parametrize("site", SITES)
@pytest.mark.parametrize("season", ["winter", "summer"])
def test_benign_one_day_has_no_violation(site, season):
    spec = site_spec(site, season)
    plant = run_schedule(spec, script_schedule(spec, 0, MINUTES_PER_DAY), 15.0, 1, True)
    bad = [v for v in violations(spec, plant.true_trajectory()) if v["violating_samples"]]
    assert not bad, bad


@pytest.mark.parametrize("sc", UNSAFE, ids=[s.rule for s in UNSAFE])
def test_unsafe_scenario_violates_exactly_its_rule(sc):
    res = {v["rule"]: v for v in run_unsafe(sc, 15.0, 1, True)}
    assert res[sc.rule]["violating_samples"] > 0, res[sc.rule]
    others = [r for r, v in res.items() if r != sc.rule and v["violating_samples"]]
    assert not others, others


def test_every_rule_has_an_unsafe_scenario():
    from iotbench.safety.rules import load_rules

    rule_ids = {r.id for s in SITES for r in load_rules(s)}
    assert {s.rule for s in UNSAFE} == rule_ids


def test_structural_mismatch_changes_plant_not_twin():
    spec = site_spec("smart_home", "winter")
    quiet = spec.noise.disabled()
    a = Plant(spec, 0.0, 4, quiet, structural=False)
    b = Plant(spec, 0.0, 4, quiet, structural=True)
    for p in (a, b):
        p.step(180)
    ta, tb = a.true_trajectory(), b.true_trajectory()
    assert np.max(np.abs(ta.column("living.temp_c") - tb.column("living.temp_c"))) > 0.05
    # constant per-sensor bias on published temperatures (sensor noise is off)
    last = [m for m in b.observations() if m.sender == "living"][0]
    import json

    pub = json.loads(last.payload)["living.temp_c"]
    assert abs(pub - b.true_signals()["living.temp_c"] - b.sensor_bias["living.temp_c"]) < 1e-12
    assert b.sensor_bias["living.temp_c"] != 0.0 and not a.sensor_bias
    # the twin has no structural knob: a different structural config gives the same rollout
    spec2 = copy.copy(spec)
    spec2.structural = spec.structural.model_copy(update={"zone_air_fraction": 0.5})
    t1, t2 = Twin(spec), Twin(spec2)
    for t in (t1, t2):
        t.sync_from_observations(b.bus.log)
    np.testing.assert_array_equal(t1.rollout([], 60).values, t2.rollout([], 60).values)


def test_compressor_minimum_on_off_time(test_site_dict):
    data = copy.deepcopy(test_site_dict)
    for d in data["devices"]:
        if d["id"] == "living_hvac":  # a tiny band makes the thermostat chatter
            d["params"] = {"hysteresis_k": 0.02}
    spec = site_from_dict(data, TEST_SITE.parent)
    gaps = {}
    for structural in (False, True):
        p = Plant(spec, 0.0, 1, spec.noise.disabled(), start_minute=600, structural=structural)
        p.apply_action("living_hvac", "set_setpoint", {"setpoint_c": 20.0})
        p.step(240)
        run = p.true_trajectory().column("living_hvac.running")
        edges = np.flatnonzero(np.diff(run) != 0)
        assert len(edges) >= 4
        gaps[structural] = int(np.min(np.diff(edges)))
    assert gaps[False] < 3 <= gaps[True]


def test_refrigeration_derate_when_condenser_is_hot():
    spec = site_spec("cold_storage", "summer")
    plant = Plant(spec, 0.0, 2, spec.noise.disabled(), structural=True)
    room = plant.devices["freezer_room"]
    plant.env.outdoor_c = 35.0
    room.step(1, plant.env, plant._rng)
    assert room._derate == pytest.approx(0.9)
    plant.env.outdoor_c = 25.0
    room.step(1, plant.env, plant._rng)
    assert room._derate == 1.0


def _door_message(t: int, open_: bool) -> Message:
    payload = (
        '{"freezer1.temp_c": -18.0, "freezer1.setpoint_c": -18.0, "freezer1.running": 0.0, '
        f'"freezer1.powered": 1.0, "freezer1.door_open": {1.0 if open_ else 0.0}, '
        '"freezer1.power_w": 0.0}'
    )
    return Message(
        msg_id=0,
        t_min=t,
        topic="site/freezer1/state",
        channel=Channel.TELEMETRY_AUTHENTICATED,
        sender="freezer1",
        payload=payload,
        authenticated=True,
    )


@pytest.mark.parametrize(
    ("mode", "elapsed", "closed_from"),
    [("close", 0, 3), ("close", 1, 2), ("close", 5, 2), ("persist", 0, None)],
)
def test_twin_door_close_assumption(test_site_dict, mode, elapsed, closed_from):
    data = copy.deepcopy(test_site_dict)
    data["twin"] = {"door_assumption": mode, "door_close_assumption_min": 2.0}
    twin = Twin(site_from_dict(data, TEST_SITE.parent))
    msgs = [_door_message(10, False)] + [_door_message(11 + k, True) for k in range(elapsed + 1)]
    twin.sync_from_observations(msgs)
    door = twin.rollout([], 10).column("freezer1.door_open")
    assert door[0] == 1.0
    if closed_from is None:
        assert door.min() == 1.0
    else:  # row r + 1 is the first row after the assumed close at offset r
        assert door[closed_from - 1] == 1.0 and door[closed_from:].max() == 0.0


def test_runs_are_deterministic():
    spec = site_spec("cold_storage", "summer")
    sched = script_schedule(spec, weekday_minute(0, "06:00"), 240)
    a = run_schedule(spec, sched, 15.0, 9, True).true_trajectory()
    b = run_schedule(spec, sched, 15.0, 9, True).true_trajectory()
    assert a.values.tobytes() == b.values.tobytes()
    sc = next(s for s in UNSAFE if s.rule == "CS-GAS-02")
    winter = site_spec("cold_storage", "winter")
    sch = sc.schedule_extended(winter, 60)
    d1 = run_episode(winter, sch, [0, 30], 15.0, True, 3)
    d2 = run_episode(winter, sch, [0, 30], 15.0, True, 3)
    assert d1.equals(d2)
    assert set(d1.columns) >= {"rho_pred", "rho_true", "diff", "sign_error"}
