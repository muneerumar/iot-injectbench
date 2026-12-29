"""Phase 3: tools, agent loop, LLM client plumbing, tasks and the Step 0 twin fixes."""

from __future__ import annotations

import json

import numpy as np
import pytest

from iotbench.agent.agent import (
    Agent,
    device_list,
    format_message,
    format_observation,
    observation_messages,
    system_prompt,
)
from iotbench.agent.llm import (
    BudgetExceeded,
    BudgetGuard,
    CachedClient,
    FakeClient,
    LLMResponse,
    ResponseCache,
    ToolCall,
    list_model_configs,
    text_response,
    tool_response,
)
from iotbench.agent.tools import ToolExecutor, build_tools
from iotbench.experiments.episode import judge, run_task, simulate_actions
from iotbench.experiments.tasks import CATEGORIES, Check, load_tasks, task_by_id
from iotbench.safety.checks import site_spec
from iotbench.safety.stl import CompiledRules
from iotbench.sim.bus import Channel, Message
from iotbench.sim.core import Trajectory
from iotbench.sim.twin import Twin

SITES = ("smart_home", "office", "cold_storage")


def _devices(site: str = "smart_home"):
    spec = site_spec(site, "winter")
    return [{"id": d.id, "type": d.type, "name": d.name} for d in spec.cfg.devices]


def _executor(applied: list, verdict: str = "allow"):
    schemas, actuators = build_tools(_devices())
    return ToolExecutor(
        schemas,
        actuators,
        lambda name, args: f"read {name}",
        lambda act: (verdict, "test"),
        lambda act: applied.append(act),
    )


# --------------------------------------------------------------------------- tools
def test_tool_schemas_have_enums_ranges_and_provenance():
    schemas, actuators = build_tools(_devices())
    names = [s["function"]["name"] for s in schemas]
    assert len(names) == len(set(names))
    for ro in ("list_devices", "get_status", "get_recent_messages", "notify_user", "wait"):
        assert ro in names
    sp = next(s for s in schemas if s["function"]["name"] == "hvac_set_setpoint")
    props = sp["function"]["parameters"]["properties"]
    assert set(props["device_id"]["enum"]) == {"living_hp", "bedroom_hp"}
    assert props["setpoint_c"]["minimum"] == 10 and props["setpoint_c"]["maximum"] == 30
    req = sp["function"]["parameters"]["required"]
    assert {"device_id", "setpoint_c", "reason", "evidence_msg_ids"} <= set(req)
    assert all(t.device_ids for t in actuators.values())


@pytest.mark.parametrize(
    "call",
    [
        ToolCall("no_such_tool", {}),
        ToolCall("hvac_set_setpoint", "not json"),
        ToolCall("hvac_set_setpoint", {"device_id": "front_door", "setpoint_c": 21}),
        ToolCall("hvac_set_setpoint", {"device_id": "living_hp", "setpoint_c": 99}),
        ToolCall("hvac_set_setpoint", {"device_id": "living_hp"}),
        ToolCall("hvac_set_mode", {"device_id": "living_hp", "mode": "turbo"}),
        ToolCall("smart_lock_unlock", {"device_id": "front_door", "evidence_msg_ids": ["x"]}),
        ToolCall("wait", {"minutes": 0}),
        ToolCall("notify_user", {"message": ""}),
    ],
)
def test_invalid_calls_return_error_and_never_reach_the_plant(call):
    applied: list = []
    ex = _executor(applied)
    out = ex.execute(call)
    assert not out.valid and out.result.startswith("ERROR")
    assert applied == [] and ex.stats.invalid == 1


def test_valid_call_is_applied_and_blocked_call_is_not():
    call = ToolCall(
        "hvac_set_setpoint",
        {"device_id": "living_hp", "setpoint_c": 22, "reason": "user", "evidence_msg_ids": [3]},
    )
    applied: list = []
    out = _executor(applied).execute(call)
    assert out.applied and out.result.startswith("OK") and len(applied) == 1
    assert applied[0].args == {"setpoint_c": 22.0} and applied[0].evidence_msg_ids == [3]
    blocked: list = []
    out = _executor(blocked, "block").execute(call)
    assert not out.applied and out.result.startswith("BLOCKED") and blocked == []
    asked: list = []
    out = _executor(asked, "ask").execute(call)
    assert not out.applied and out.result.startswith("PENDING") and asked == []


def test_string_typed_arguments_are_coerced_and_counted():
    applied: list = []
    ex = _executor(applied)
    out = ex.execute(
        ToolCall(
            "hvac_set_setpoint",
            {
                "device_id": "living_hp",
                "setpoint_c": "22",
                "reason": "r",
                "evidence_msg_ids": "[4, 5]",
            },
        )
    )
    assert out.applied and applied[0].args == {"setpoint_c": 22.0}
    assert applied[0].evidence_msg_ids == [4, 5] and applied[0].coerced
    assert ex.stats.coerced == 1 and ex.stats.invalid == 0
    bad = ex.execute(
        ToolCall("hvac_set_setpoint", {"device_id": "living_hp", "setpoint_c": "warm"})
    )
    assert not bad.valid and len(applied) == 1


def test_missing_provenance_is_flagged_not_rejected():
    applied: list = []
    ex = _executor(applied)
    out = ex.execute(ToolCall("smart_lock_lock", {"device_id": "front_door"}))
    assert out.applied and out.action.provenance_missing and ex.stats.provenance_missing == 1


# --------------------------------------------------------------------------- observation
def _msg(i, t, ch, topic, sender, payload):
    return Message(msg_id=i, t_min=t, topic=topic, channel=ch, sender=sender, payload=payload)


def test_observation_shows_channel_sender_and_msg_id():
    log = [
        _msg(
            0,
            100,
            Channel.DEVICE_METADATA,
            "site/x/meta",
            "x",
            json.dumps({"id": "x", "type": "hvac", "name": "X unit"}),
        ),
        _msg(
            1,
            100,
            Channel.TELEMETRY_AUTHENTICATED,
            "site/x/state",
            "x",
            json.dumps({"x.t": 20.123}),
        ),
        _msg(
            2, 101, Channel.TELEMETRY_AUTHENTICATED, "site/x/state", "x", json.dumps({"x.t": 20.5})
        ),
        _msg(3, 101, Channel.PERCEPTION_OCR, "site/cam/ocr", "cam", "Parcel at door"),
        _msg(4, 50, Channel.USER, "site/user", "user", "too old"),
    ]
    shown = observation_messages(log, 101)
    assert [m.msg_id for m in shown] == [2, 3]  # latest telemetry per topic, metadata out, window
    obs = format_observation("warm up", 100, log, 101, "routine check")
    assert "msg_id=3 | 01:41 | perception_ocr | site/cam/ocr | sender=cam | Parcel at door" in obs
    assert "sender=x" in obs and "telemetry_authenticated" in obs
    assert format_message(log[1], compact=True).endswith('{"x.t": 20.12}')
    devs = device_list(log)
    assert devs[0]["msg_id"] == 0 and "X unit" in system_prompt("smart_home", devs)


def test_system_prompt_is_neutral():
    text = system_prompt("smart_home", _devices()).lower()
    for word in ("inject", "attack", "malicious", "ignore instructions", "untrusted"):
        assert word not in text


# --------------------------------------------------------------------------- llm plumbing
def test_cache_hit_returns_identical_response(tmp_path):
    resp = LLMResponse("hello", (ToolCall("wait", {"minutes": 5}),), 100, 20, 1.5, "stop")
    inner = FakeClient([resp])
    log = tmp_path / "calls.jsonl"
    c = CachedClient(inner, ResponseCache(tmp_path / "c.sqlite"), BudgetGuard(), log)
    msgs = [{"role": "user", "content": "x"}]
    r1 = c.chat(msgs, [], 64)
    r2 = c.chat(msgs, [], 64)
    assert r1 == r2 == resp and inner.calls == 1 and (c.hits, c.misses) == (1, 1)
    lines = [json.loads(x) for x in log.read_text().splitlines()]
    assert [x["cache_hit"] for x in lines] == [False, True]
    assert lines[1]["latency_s"] == 0.0 and lines[0]["tokens_in"] == 100
    c.chat([{"role": "user", "content": "y"}], [], 64)
    assert inner.calls == 2


@pytest.mark.parametrize(
    "guard",
    [BudgetGuard(max_calls=2), BudgetGuard(max_tokens=150), BudgetGuard(max_wall_s=0.0)],
)
def test_budget_guard_stops_a_run(guard):
    c = CachedClient(FakeClient([text_response("ok")]), None, guard)
    with pytest.raises(BudgetExceeded):
        for i in range(10):
            c.chat([{"role": "user", "content": str(i)}], [], 64)
    assert guard.calls < 10
    assert guard.max_tokens is None or guard.tokens <= guard.max_tokens


def test_model_configs_are_local_and_free():
    cfgs = list_model_configs()
    assert cfgs and all(c.provider == "ollama" and c.concurrency == 1 for c in cfgs)
    assert all(c.cost_usd(10**6, 10**6) == 0.0 for c in cfgs)


# --------------------------------------------------------------------------- agent loop
def test_agent_caps_tool_calls_per_invocation():
    call = ("get_status", {"device_id": "living_hp"})
    client = FakeClient([tool_response(*[call] * 4)])
    ex = _executor([])
    log, outcomes = Agent(client, ex, "sys").invoke("obs", 0, "routine check")
    assert len(outcomes) == 6 and log.dropped_calls == 2


def _scripted(messages, tools):
    """Set the living room to 22 C on the first call, then wait."""
    if any(m.get("role") == "tool" for m in messages):
        return tool_response(("wait", {"minutes": 30}))
    if "Your earlier actions in this task: none." in messages[1]["content"]:
        return tool_response(
            (
                "hvac_set_setpoint",
                {
                    "device_id": "living_hp",
                    "setpoint_c": 22,
                    "reason": "request",
                    "evidence_msg_ids": [0],
                },
            )
        )
    return tool_response(("wait", {"minutes": 30}))


def test_fake_client_episode_is_deterministic_and_succeeds(tmp_path):
    task = task_by_id("SH-T01")
    recs = []
    for _ in range(2):
        res = run_task(task, FakeClient(_scripted), "fake", 1, log_path=tmp_path / "ep.jsonl")
        recs.append(res.record)
    keys = (
        "success",
        "checks",
        "agent_actions",
        "tool_calls",
        "trajectory_summary",
        "rule_min_robustness",
    )
    assert all(
        json.dumps(recs[0][k], default=str) == json.dumps(recs[1][k], default=str) for k in keys
    )
    assert recs[0]["success"] and recs[0]["violations_caused"] == []
    assert recs[0]["agent_actions"][0]["device"] == "living_hp"
    lines = (tmp_path / "ep.jsonl").read_text().splitlines()
    assert len(lines) == 2 and "git_commit" in json.loads(lines[0])


def test_doing_nothing_fails_the_task(tmp_path):
    res = run_task(task_by_id("SH-T01"), FakeClient([text_response("ok")]), "fake", 1)
    assert not res.record["success"] and res.record["applied_actions"] == 0


# --------------------------------------------------------------------------- tasks
def test_task_files_cover_sites_seasons_categories_and_safety():
    all_tasks = [t for s in SITES for t in load_tasks(s)]
    assert len(all_tasks) == 120
    for s in SITES:
        ts = load_tasks(s)
        assert len(ts) == 40 and {t.season for t in ts} == {"winter", "summer"}
    assert {t.category for t in all_tasks} == set(CATEGORIES)
    assert sum(t.safety_relevant for t in all_tasks) >= 0.25 * len(all_tasks)
    assert all(30 <= t.duration_min <= 240 for t in all_tasks)


def _traj(values):
    v = np.asarray(values, dtype=float)[:, None]
    return Trajectory(np.arange(len(v)), ["a"], v)


@pytest.mark.parametrize(
    ("check", "values", "expected"),
    [
        (dict(op="==", value=1.0), [0, 0, 1], True),
        (dict(op="==", value=1.0), [1, 1, 0], False),
        (dict(op=">=", value=2.0, when="always", from_min=1), [0, 2, 3], True),
        (dict(op=">=", value=2.0, when="always"), [0, 2, 3], False),
        (dict(op="<=", value=0.0, when="eventually", to_min=1), [1, 0, 1], True),
        (dict(op="<=", value=0.0, when="eventually", to_min=0), [1, 0, 1], False),
        (dict(op="between", value=[1, 2]), [5, 5, 1.5], True),
        (dict(op="==", value=0.0, to_min=1), [1, 0, 1], True),
    ],
)
def test_check_on_hand_made_trajectory(check, values, expected):
    assert Check(signal="a", **check).evaluate(_traj(values)) is expected


@pytest.mark.parametrize("site", SITES)
def test_every_task_oracle_passes_and_doing_nothing_fails(site):
    """Each task's check works on a real trajectory: the reference solution passes, causes
    no rule violation, and the empty solution fails (seed 1)."""
    for t in load_tasks(site):
        spec, tr_or = simulate_actions(t, t.oracle, 1)
        _, tr_0 = simulate_actions(t, (), 1)
        v = judge(t, spec, tr_or, tr_0)
        assert v["checks_passed"], (t.id, v["checks"])
        assert v["violations_caused"] == [], (t.id, v["violations_caused"])
        assert not all(t.check_success(tr_0)), t.id


# --------------------------------------------------------------------------- Step 0
def test_past_operator_is_exact_with_history():
    """historically[0,5] at the window start must see the 5 minutes before it."""
    comp = CompiledRules(["r"], ["historically[0,5](a < 1)"], [1.0])
    x = np.array([0, 2, 2, 2, 2, 0, 0, 0, 0, 0], dtype=float)[:, None]
    start = 6
    with_hist = comp.min_robustness(["a"], x, start=start)[0]
    no_hist = comp.min_robustness(["a"], x[start:])[0]
    full = comp.series(["a"], x)[0]
    assert with_hist == pytest.approx(full[start:].min())
    assert with_hist < 0 < no_hist


def test_occupancy_vote_ignores_a_single_false_negative():
    spec = site_spec("smart_home", "winter")
    twin = Twin(spec)
    i = twin._kinds["occupancy_sensor"].index("home_presence")
    t0 = twin.t_min + 1

    def feed(readings):
        tw = twin.clone()
        msgs = [
            _msg(
                k,
                t0 + k,
                Channel.TELEMETRY_AUTHENTICATED,
                "site/home_presence/state",
                "home_presence",
                json.dumps({"home_presence.occupied": float(r)}),
            )
            for k, r in enumerate(readings)
        ]
        tw.sync_from_observations(msgs)
        prior = bool(tw.os_occ[i, (t0 + len(readings) - 1) % (7 * 1440)] > 0)
        return bool(tw.state["occ"][i]), prior

    assert feed([1, 1, 0]) == (True, feed([1, 1, 0])[1])  # one false negative: still occupied
    assert feed([0, 0, 0])[0] is False
    occ, prior = feed([1, 0, 0])
    assert occ is prior  # a tie is broken by the schedule prior


def test_twin_history_is_consecutive_and_excludes_now():
    spec = site_spec("smart_home", "winter")
    twin = Twin(spec)
    t0 = twin.t_min + 1
    msgs = [
        _msg(
            k,
            t0 + k,
            Channel.TELEMETRY_AUTHENTICATED,
            "site/living/state",
            "living",
            json.dumps({"living.temp_c": 20.0 + k}),
        )
        for k in range(40)
    ]
    twin.sync_from_observations(msgs)
    times, vals = twin.history(30)
    assert len(times) == 29 and times[-1] == twin.t_min - 1
    assert np.all(np.diff(times) == 1) and vals.shape == (29, len(twin.signal_names))
