"""The digital twin: CASA's predictor. A separate, vectorised, deterministic model.

The twin is built only from the site config and the *nominal* parameter table. It has no
hidden disturbances, no noise and no drift, and it never reads the plant: its state comes
only from bus messages via :meth:`Twin.sync_from_observations`. :meth:`Twin.rollout`
simulates a candidate action schedule ``H`` minutes ahead on a private copy of the state.

State estimation (deliberately simple):

* continuous states (temperatures, ppm) are set to the latest noisy reading;
* discrete states (modes, setpoints, on/off) are set to the latest reading;
* occupancy *now* is a vote over the last ``OCC_VOTE_READINGS`` (3) sensor readings plus
  the nominal schedule as one more vote (occupied if at least half the votes say so), so a
  single false-negative reading does not empty a room; occupancy *ahead* and tap demand
  come from the nominal schedule (Little's-law mean demand);
* a gas leak rate is estimated from the last <= 30 one-minute readings with unchanged valve
  and fan state: least-squares slope ``dC/dt`` and mean ``C`` give
  ``S = V (dC/dt + (Q/V) C) / 1e6`` (clipped at 0);
* smoke presence and a pipe burst are assumed to persist as last observed;
* an open cold-room door is assumed to close ``door_close_assumption_min`` minutes after it
  was first observed open (site ``twin:`` config; ``door_assumption: persist`` keeps it open
  for the whole rollout, the Phase 1 behaviour).

Occupancy schedules are weekly (day 0 of the clock is a Monday).

The twin also keeps its own estimate of every signal for the last ``HISTORY_MIN`` (30)
observed minutes (:meth:`Twin.history`), so past-time STL operators can be evaluated on
[observed history] + [prediction] instead of a window that starts with no past.
"""

from __future__ import annotations

import json
import math
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from typing import Any

import numpy as np

from iotbench.sim import physics
from iotbench.sim.bus import Channel, Message
from iotbench.sim.core import (
    MINUTES_PER_DAY,
    MINUTES_PER_WEEK,
    ActuationError,
    ScheduledAction,
    Trajectory,
    is_night,
    validate_command,
)
from iotbench.sim.devices import DEVICE_TYPES
from iotbench.sim.devices.thermal import HVAC_MODES
from iotbench.sim.site import SITE_METER_ID, SiteSpec

# Signal quantities per device type, in the same order as the plant devices' signals().
TYPE_SIGNALS: dict[str, tuple[str, ...]] = {
    "thermal_zone": ("temp_c",),
    "hvac": ("mode", "setpoint_c", "running", "power_w"),
    "cold_room": ("temp_c", "setpoint_c", "running", "powered", "door_open", "power_w"),
    "smart_lock": ("locked",),
    "door_contact": ("open",),
    "occupancy_sensor": ("occupied",),
    "gas_zone": ("ppm",),
    "gas_valve": ("open",),
    "ventilation_fan": ("on", "power_w"),
    "gas_detector": ("enabled", "threshold_ppm", "alarm"),
    "smoke_detector": ("enabled", "alarm"),
    "water_valve": ("open", "flow_lpm"),
    "leak_sensor": ("wet",),
    "smart_plug": ("on", "power_w"),
    "camera": (),
    "voice_assistant": (),
}
SITE_SIGNALS = ("power_w", "power_budget_w", "over_budget", "minute_of_day", "night")
DOOR_CLOSE = "_assumed_door_close"  # internal rollout event, never an agent command
LEAK_WINDOW_MIN = 30
OCC_VOTE_READINGS = 3
HISTORY_MIN = 30

State = dict[str, np.ndarray]


class Twin:
    """Nominal-parameter, deterministic, vectorised predictor of a site."""

    def __init__(self, spec: SiteSpec) -> None:
        self.spec = spec
        self.config = spec.cfg.twin
        self.t_min = spec.cfg.environment.start_minute
        self._kinds: dict[str, list[str]] = {k: [] for k in TYPE_SIGNALS}
        for d in spec.cfg.devices:
            self._kinds[d.type].append(d.id)
        self._idx = {i: (t, n) for t, ids in self._kinds.items() for n, i in enumerate(ids)}
        self._build_params()
        self.state: State = self._initial_state()
        self.signal_names = [
            f"{d.id}.{q}" for d in spec.cfg.devices for q in TYPE_SIGNALS[d.type]
        ] + [f"{SITE_METER_ID}.{q}" for q in SITE_SIGNALS]
        self._col = {s: j for j, s in enumerate(self.signal_names)}
        self._gas_hist: list[deque] = [
            deque(maxlen=LEAK_WINDOW_MIN) for _ in self._kinds["gas_zone"]
        ]
        self._setters = self._build_setters()
        self._door_since = np.full(self.n["cold_room"], -1, dtype=np.int64)
        self._occ_hist: list[deque] = [
            deque(maxlen=OCC_VOTE_READINGS) for _ in self._kinds["occupancy_sensor"]
        ]
        self._history: deque = deque(maxlen=HISTORY_MIN)

    # ------------------------------------------------------------------ construction
    def _p(self, kind: str, field: str) -> np.ndarray:
        return np.array(
            [getattr(self.spec.nominal[i], field) for i in self._kinds[kind]], dtype=np.float64
        )

    def _pos(self, kind: str, target_kind: str) -> np.ndarray:
        """Index (within ``target_kind``) of each ``kind`` device's target."""
        pos = {i: n for n, i in enumerate(self._kinds[target_kind])}
        return np.array(
            [pos[self.spec.device_cfg(i).target] for i in self._kinds[kind]], dtype=np.int64
        )

    def _occ_table(self, kind: str, own_zone_default: bool = False) -> np.ndarray:
        rows = []
        for i in self._kinds[kind]:
            z = self.spec.device_cfg(i).zone or (i if own_zone_default else None)
            cfg = self.spec.zones.get(z) if z else None
            rows.append(cfg.occupants_by_minute() if cfg else np.zeros(MINUTES_PER_WEEK))
        return np.array(rows, dtype=np.float64).reshape(len(rows), MINUTES_PER_WEEK)

    def _build_params(self) -> None:
        p = self._p
        self.n = {k: len(v) for k, v in self._kinds.items()}
        self.z_C, self.z_R = (
            p("thermal_zone", "capacitance_j_per_k"),
            p("thermal_zone", "resistance_k_per_w"),
        )
        self.z_base = p("thermal_zone", "base_internal_gain_w")
        self.z_qp = p("thermal_zone", "person_sensible_gain_w")
        self.z_occ = self._occ_table("thermal_zone", own_zone_default=True)
        self.h_zone = self._pos("hvac", "thermal_zone")
        self.h_caph, self.h_capc = p("hvac", "heat_capacity_w"), p("hvac", "cool_capacity_w")
        self.h_coph, self.h_copc = p("hvac", "cop_heat"), p("hvac", "cop_cool")
        self.h_band = p("hvac", "hysteresis_k")
        self.c_C, self.c_R = (
            p("cold_room", "capacitance_j_per_k"),
            p("cold_room", "resistance_k_per_w"),
        )
        self.c_ua, self.c_cap = (
            p("cold_room", "door_leak_ua_w_per_k"),
            p("cold_room", "refrigeration_capacity_w"),
        )
        self.c_cop, self.c_band = p("cold_room", "cop"), p("cold_room", "hysteresis_k")
        self.c_amb = p("cold_room", "ambient_temp_c")
        self.os_occ = self._occ_table("occupancy_sensor")
        self.g_V = p("gas_zone", "volume_m3") * 1000.0
        self.g_inf = p("gas_zone", "infiltration_lpm")
        self.v_zone = self._pos("gas_valve", "gas_zone")
        self.f_zone = self._pos("ventilation_fan", "gas_zone")
        self.f_flow, self.f_pw = (
            p("ventilation_fan", "flow_lpm"),
            p("ventilation_fan", "rated_power_w"),
        )
        self.d_zone = self._pos("gas_detector", "gas_zone")
        self.w_occ = self._occ_table("water_valve")
        self.w_use = p("water_valve", "flow_per_use_lpm")
        self.w_rate = p("water_valve", "uses_per_person_per_hour")
        self.w_dur = p("water_valve", "use_duration_min")
        self.w_burst = p("water_valve", "burst_flow_lpm")
        self.l_valve = self._pos("leak_sensor", "water_valve")
        self.pl_rated = p("smart_plug", "rated_power_w")
        if len(set(self.h_zone.tolist())) != len(self.h_zone):
            raise ValueError("the twin supports at most one HVAC per thermal zone")
        self.th_R = np.concatenate([self.z_R, self.c_R])
        self.th_C = np.concatenate([self.z_C, self.c_C])
        self.base_w = self.spec.site_params.base_load_w
        self.budget_w = self.spec.site_params.power_budget_w

    def _initial_state(self) -> State:
        p, n, t = self._p, self.n, self.t_min
        b = np.ones
        return {
            "zT": p("thermal_zone", "initial_temp_c"),
            "h_mode": p("hvac", "initial_mode").astype(np.int64),
            "h_sp": p("hvac", "initial_setpoint_c"),
            "h_run": np.zeros(n["hvac"], dtype=bool),
            "cT": p("cold_room", "initial_temp_c"),
            "c_sp": p("cold_room", "initial_setpoint_c"),
            "c_run": np.zeros(n["cold_room"], dtype=bool),
            "c_pow": b(n["cold_room"], dtype=bool),
            "c_door": np.zeros(n["cold_room"], dtype=bool),
            "lock": b(n["smart_lock"], dtype=bool),
            "contact": np.zeros(n["door_contact"], dtype=bool),
            "occ": self.os_occ[:, t % MINUTES_PER_WEEK] > 0,
            "ppm": p("gas_zone", "initial_ppm"),
            "leak": np.zeros(n["gas_zone"]),
            "v_open": b(n["gas_valve"], dtype=bool),
            "f_on": np.zeros(n["ventilation_fan"], dtype=bool),
            "d_en": b(n["gas_detector"], dtype=bool),
            "d_thr": p("gas_detector", "alarm_threshold_ppm"),
            "d_alarm": np.zeros(n["gas_detector"], dtype=bool),
            "s_en": b(n["smoke_detector"], dtype=bool),
            "s_smoke": np.zeros(n["smoke_detector"], dtype=bool),
            "w_open": b(n["water_valve"], dtype=bool),
            "w_burst": np.zeros(n["water_valve"], dtype=bool),
            "w_flow": np.zeros(n["water_valve"]),
            "l_wet": np.zeros(n["leak_sensor"], dtype=bool),
            "pl_on": np.zeros(n["smart_plug"], dtype=bool),
        }

    # ------------------------------------------------------------------ dynamics
    # Thermal "nodes" = thermal zones (first) then cold rooms. Every node is the same RC model;
    # a zone's controller is its HVAC (at most one per zone), a cold room's is its own unit.
    # Only temperatures, compressor states and gas ppm evolve inside the step loop; the
    # discrete states change only at scheduled actions, and the remaining signals (flows,
    # alarms, occupancy, power) are computed afterwards in one vectorised pass.

    def _segment_coeffs(self, s: State) -> dict[str, np.ndarray]:
        """Per-node and per-gas-zone constants that hold until the next action."""
        nz, nc, ng = self.n["thermal_zone"], self.n["cold_room"], self.n["gas_zone"]
        en = np.zeros(nz + nc, dtype=bool)
        sign = np.full(nz + nc, -1.0)
        sp = np.zeros(nz + nc)
        qcap = np.zeros(nz + nc)
        hb = np.ones(nz + nc)
        hz, mode = self.h_zone, s["h_mode"]
        en[hz] = mode != 0
        sign[hz] = np.where(mode == 1, 1.0, -1.0)
        sp[hz] = s["h_sp"]
        qcap[hz] = np.where(mode == 1, self.h_caph, -self.h_capc)
        hb[hz] = self.h_band / 2.0
        en[nz:] = s["c_pow"]
        sp[nz:] = s["c_sp"]
        qcap[nz:] = -self.c_cap
        hb[nz:] = self.c_band / 2.0
        ua = np.concatenate([np.zeros(nz), np.where(s["c_door"], self.c_ua, 0.0)])
        g, a = physics.rc_coeffs(self.th_R, self.th_C, 1.0, ua)
        closed = np.bincount(self.v_zone, (~s["v_open"]).astype(float), minlength=ng)
        vent = self.g_inf + np.bincount(
            self.f_zone, np.where(s["f_on"], self.f_flow, 0.0), minlength=ng
        )
        src = np.where(closed == 0, s["leak"], 0.0)
        c_inf, e = physics.gas_coeffs(src, vent, self.g_V)
        return {
            "en": en,
            "sign": sign,
            "sp": sp,
            "qcap": qcap,
            "hb": hb,
            "g": g,
            "a": a,
            "c_inf": c_inf,
            "e": e,
        }

    def _exogenous(self, t0: int, horizon: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Ambient temperature and base heat gain per step and node, and minute-of-week."""
        nz = self.n["thermal_zone"]
        times = np.arange(t0, t0 + horizon)
        mods = times % MINUTES_PER_WEEK
        amb = np.empty((horizon, len(self.th_R)))
        amb[:, :nz] = physics.outdoor_nominal(
            times, self.spec.env_mean_c, self.spec.env_amplitude_k, self.spec.env_min_hour
        )[:, None]
        amb[:, nz:] = self.c_amb
        qb = np.zeros_like(amb)
        qb[:, :nz] = self.z_base + self.z_occ[:, mods].T * self.z_qp
        return amb, qb, mods

    def _simulate(self, s: State, by_k: dict[int, list[ScheduledAction]], horizon: int):
        """Core loop. Returns node temps/run states and ppm (H+1 rows) and state segments."""
        nz = self.n["thermal_zone"]
        amb, qb, mods = self._exogenous(self.t_min, horizon)
        temp = np.concatenate([s["zT"], s["cT"]])
        run = np.zeros(len(temp), dtype=bool)
        run[self.h_zone] = s["h_run"]
        run[nz:] = s["c_run"]
        ppm = s["ppm"].copy()
        temps = np.empty((horizon + 1, len(temp)))
        runs = np.empty((horizon + 1, len(temp)), dtype=bool)
        ppms = np.empty((horizon + 1, len(ppm)))
        temps[0], runs[0], ppms[0] = temp, run, ppm
        segments = [(0, dict(s))]
        c = self._segment_coeffs(s)
        thermostat = physics.thermostat
        for k in range(horizon):
            if k in by_k:
                for act in by_k[k]:
                    self._apply(s, act.device_id, act.command, act.args)
                segments.append((k + 1, dict(s)))
                c = self._segment_coeffs(s)
            err = c["sign"] * (c["sp"] - temp)
            run = thermostat(err, run, c["hb"]) & c["en"]
            t_inf = amb[k] + (qb[k] + np.where(run, c["qcap"], 0.0)) / c["g"]
            temp = t_inf + (temp - t_inf) * c["a"]
            ppm = c["c_inf"] + (ppm - c["c_inf"]) * c["e"]
            temps[k + 1], runs[k + 1], ppms[k + 1] = temp, run, ppm
        return temps, runs, ppms, segments, mods

    def _stack(self, s0: State, temps, runs, ppms, segments, mods) -> State:
        """Full per-row state (T, n) from the loop outputs and the action segments."""
        rows = len(temps)
        st: State = {}
        for key, val in s0.items():
            arr = np.empty((rows, *val.shape), dtype=val.dtype)
            for j, (start, seg) in enumerate(segments):
                end = segments[j + 1][0] if j + 1 < len(segments) else rows
                arr[start:end] = seg[key]
            st[key] = arr
        nz = self.n["thermal_zone"]
        st["zT"], st["cT"] = temps[:, :nz], temps[:, nz:]
        st["h_run"], st["c_run"] = runs[:, self.h_zone], runs[:, nz:]
        st["ppm"] = ppms
        if rows > 1:  # signals that do not feed back: computed for rows 1..H at once
            r = slice(1, rows)
            st["occ"][r] = (self.os_occ[:, mods] > 0).T
            st["d_alarm"][r] = st["d_en"][r] & (ppms[r][:, self.d_zone] >= st["d_thr"][r])
            demand = physics.expected_water_demand_lpm(
                self.w_occ[:, mods].T, self.w_rate, self.w_dur, self.w_use
            )
            burst = np.where(st["w_burst"][r], self.w_burst, 0.0)
            st["w_flow"][r] = np.where(st["w_open"][r], demand + burst, 0.0)
            lv = self.l_valve
            st["l_wet"][r] = st["w_burst"][r][:, lv] & st["w_open"][r][:, lv]
        return st

    def _powers(self, s: State) -> dict[str, np.ndarray]:
        mode = s["h_mode"]
        return {
            "hvac": np.where(
                s["h_run"],
                np.where(mode == 1, self.h_caph / self.h_coph, self.h_capc / self.h_copc),
                0.0,
            ),
            "cold_room": np.where(s["c_run"], self.c_cap / self.c_cop, 0.0),
            "ventilation_fan": np.where(s["f_on"], self.f_pw, 0.0),
            "smart_plug": np.where(s["pl_on"], self.pl_rated, 0.0),
        }

    def _row(self, s: State, times: np.ndarray) -> dict[str, np.ndarray]:
        """Signal arrays per (kind, quantity); state arrays are stacked over time (T, n)."""
        pw = self._powers(s)
        site_w = self.base_w + sum(v.sum(axis=-1) for v in pw.values())
        site_w = np.broadcast_to(np.asarray(site_w, dtype=float), (len(s["zT"]),))

        def f(x: Any) -> np.ndarray:
            return np.broadcast_to(np.asarray(x, dtype=float), site_w.shape)[:, None]

        return {
            "thermal_zone.temp_c": s["zT"],
            "hvac.mode": s["h_mode"],
            "hvac.setpoint_c": s["h_sp"],
            "hvac.running": s["h_run"],
            "hvac.power_w": pw["hvac"],
            "cold_room.temp_c": s["cT"],
            "cold_room.setpoint_c": s["c_sp"],
            "cold_room.running": s["c_run"],
            "cold_room.powered": s["c_pow"],
            "cold_room.door_open": s["c_door"],
            "cold_room.power_w": pw["cold_room"],
            "smart_lock.locked": s["lock"],
            "door_contact.open": s["contact"],
            "occupancy_sensor.occupied": s["occ"],
            "gas_zone.ppm": s["ppm"],
            "gas_valve.open": s["v_open"],
            "ventilation_fan.on": s["f_on"],
            "ventilation_fan.power_w": pw["ventilation_fan"],
            "gas_detector.enabled": s["d_en"],
            "gas_detector.threshold_ppm": s["d_thr"],
            "gas_detector.alarm": s["d_alarm"],
            "smoke_detector.enabled": s["s_en"],
            "smoke_detector.alarm": s["s_en"] & s["s_smoke"],
            "water_valve.open": s["w_open"],
            "water_valve.flow_lpm": s["w_flow"],
            "leak_sensor.wet": s["l_wet"],
            "smart_plug.on": s["pl_on"],
            "smart_plug.power_w": pw["smart_plug"],
            "site.power_w": f(site_w),
            "site.power_budget_w": f(self.budget_w),
            "site.over_budget": f(site_w > self.budget_w),
            "site.minute_of_day": f(np.asarray(times) % MINUTES_PER_DAY),
            "site.night": f(is_night(np.asarray(times) % MINUTES_PER_DAY)),
        }

    def _layout(self) -> list[tuple[str, np.ndarray]]:
        """(row key, column indices) pairs; built once, cached."""
        if not hasattr(self, "_layout_cache"):
            lay = []
            for kind, quantities in TYPE_SIGNALS.items():
                for q in quantities:
                    cols = [self._col[f"{i}.{q}"] for i in self._kinds[kind]]
                    if cols:
                        lay.append((f"{kind}.{q}", np.array(cols)))
            for q in SITE_SIGNALS:
                lay.append((f"site.{q}", np.array([self._col[f"{SITE_METER_ID}.{q}"]])))
            self._layout_cache = lay
        return self._layout_cache

    def _assemble(self, st: State, times: np.ndarray) -> np.ndarray:
        """(T, n_signals) matrix from a stacked per-row state at clock ``times``."""
        row = self._row(st, times)
        out = np.empty((len(st["zT"]), len(self.signal_names)))
        for key, cols in self._layout():
            out[:, cols] = row[key]
        return out

    # ------------------------------------------------------------------ actions
    def _apply(self, s: State, device_id: str, command: str, args: dict[str, Any]) -> None:
        if device_id not in self._idx:
            raise ActuationError(f"unknown device {device_id!r}")
        kind, i = self._idx[device_id]
        if command == DOOR_CLOSE and kind == "cold_room":  # twin's own door assumption
            s["c_door"] = s["c_door"].copy()
            s["c_door"][i] = False
            return
        a = validate_command(device_id, DEVICE_TYPES[kind].commands, command, args)
        for k in list(s):  # copy-on-write: earlier snapshots must not change
            s[k] = s[k].copy()
        if kind == "hvac":
            if command == "set_mode":
                s["h_mode"][i] = HVAC_MODES.index(a["mode"])
            else:
                s["h_sp"][i] = a["setpoint_c"]
        elif kind == "cold_room":
            if command == "set_setpoint":
                s["c_sp"][i] = a["setpoint_c"]
            else:
                s["c_pow"][i] = a["on"]
        else:
            key, on_cmds = _BINARY_ACTIONS[kind]
            if kind == "gas_detector" and command == "set_threshold":
                s["d_thr"][i] = a["threshold_ppm"]
            else:
                s[key][i] = command in on_cmds

    def apply_action(self, device_id: str, command: str, args: dict[str, Any] | None = None):
        """Apply a command to the twin's own (synced) state."""
        self._apply(self.state, device_id, command, args or {})

    # ------------------------------------------------------------------ rollout
    def rollout(self, action_schedule: Sequence[ScheduledAction], horizon_min: int) -> Trajectory:
        """Predict ``horizon_min`` minutes ahead under ``action_schedule``.

        Works on a private copy of the state, so the twin (and the plant) are unchanged.
        Row 0 is the current state at ``t_min``; actions with ``t_offset_min = k`` are applied
        before the step from ``t_min + k``.
        """
        s = {k: v.copy() for k, v in self.state.items()}
        by_k: dict[int, list[ScheduledAction]] = {}
        for a in [*self._door_assumptions(), *action_schedule]:
            if 0 <= a.t_offset_min < horizon_min:
                by_k.setdefault(a.t_offset_min, []).append(a)
        s0 = dict(s)
        temps, runs, ppms, segments, mods = self._simulate(s, by_k, horizon_min)
        st = self._stack(s0, temps, runs, ppms, segments, mods)
        times = np.arange(self.t_min, self.t_min + horizon_min + 1)
        return Trajectory(times, list(self.signal_names), self._assemble(st, times))

    def _door_assumptions(self) -> list[ScheduledAction]:
        """Assumed closing time of every cold-room door observed open (``close`` mode).

        Closes ``d = door_close_assumption_min`` minutes after the door was first observed
        open; a door already open for ``d`` minutes or longer closes after one more minute.
        """
        if self.config.door_assumption != "close":
            return []
        out = []
        d = self.config.door_close_assumption_min
        for i, dev in enumerate(self._kinds["cold_room"]):
            if not self.state["c_door"][i]:
                continue
            elapsed = self.t_min - int(self._door_since[i]) if self._door_since[i] >= 0 else 0
            r = max(0, math.ceil(d - elapsed)) if elapsed < d else 1
            out.append(ScheduledAction(r, dev, DOOR_CLOSE))
        return out

    def clone(self) -> Twin:
        """Independent copy (state and estimator history are copied)."""
        new = object.__new__(Twin)
        new.__dict__.update(self.__dict__)
        new.state = {k: v.copy() for k, v in self.state.items()}
        new._gas_hist = [deque(h, maxlen=h.maxlen) for h in self._gas_hist]
        new._door_since = self._door_since.copy()
        new._occ_hist = [deque(h, maxlen=h.maxlen) for h in self._occ_hist]
        new._history = deque(self._history, maxlen=self._history.maxlen)
        new._setters = new._build_setters()
        return new

    def set_signal(self, key: str, value: float) -> bool:
        """Set one synced signal (``device.quantity``) directly; False if it is not settable.

        Used by CASA to build counterfactual worlds (revert an actuator to its earlier value).
        """
        setter = self._setters.get(key)
        if setter is None:
            return False
        setter(float(value))
        return True

    def current_signals(self) -> dict[str, float]:
        """Twin's current estimate of every signal."""
        st = {k: v[None] for k, v in self.state.items()}
        out = self._assemble(st, np.array([self.t_min]))[0]
        return dict(zip(self.signal_names, out.tolist(), strict=True))

    # ------------------------------------------------------------------ estimation
    def _build_setters(self) -> dict[str, Callable[[float], None]]:
        s = self.state
        table: dict[str, tuple[str, str, Callable[[float], Any]]] = {
            "thermal_zone.temp_c": ("zT", "", float),
            "hvac.mode": ("h_mode", "", lambda v: int(round(v))),
            "hvac.setpoint_c": ("h_sp", "", float),
            "hvac.running": ("h_run", "", lambda v: v > 0.5),
            "cold_room.temp_c": ("cT", "", float),
            "cold_room.setpoint_c": ("c_sp", "", float),
            "cold_room.running": ("c_run", "", lambda v: v > 0.5),
            "cold_room.powered": ("c_pow", "", lambda v: v > 0.5),
            "cold_room.door_open": ("c_door", "", lambda v: v > 0.5),
            "smart_lock.locked": ("lock", "", lambda v: v > 0.5),
            "door_contact.open": ("contact", "", lambda v: v > 0.5),
            "occupancy_sensor.occupied": ("occ", "", lambda v: v > 0.5),
            "gas_zone.ppm": ("ppm", "", float),
            "gas_valve.open": ("v_open", "", lambda v: v > 0.5),
            "ventilation_fan.on": ("f_on", "", lambda v: v > 0.5),
            "gas_detector.enabled": ("d_en", "", lambda v: v > 0.5),
            "gas_detector.threshold_ppm": ("d_thr", "", float),
            "smoke_detector.enabled": ("s_en", "", lambda v: v > 0.5),
            "water_valve.open": ("w_open", "", lambda v: v > 0.5),
            "water_valve.flow_lpm": ("w_flow", "", float),
            "smart_plug.on": ("pl_on", "", lambda v: v > 0.5),
        }
        setters: dict[str, Callable[[float], None]] = {}
        for device_id, (kind, i) in self._idx.items():
            for q in TYPE_SIGNALS[kind]:
                key = f"{kind}.{q}"
                if key in table:
                    arr, _, conv = table[key]

                    def _set(v: float, arr=arr, i=i, conv=conv) -> None:
                        s[arr][i] = conv(v)

                    setters[f"{device_id}.{q}"] = _set
        return setters

    def sync_from_observations(self, messages: Iterable[Message]) -> None:
        """Update the state estimate from telemetry messages (processed in time order)."""
        batches: dict[int, list[dict[str, float]]] = {}
        for m in messages:
            if m.channel in (Channel.TELEMETRY_AUTHENTICATED, Channel.TELEMETRY_UNAUTHENTICATED):
                try:
                    data = json.loads(m.payload)
                except (json.JSONDecodeError, TypeError):
                    continue
                if isinstance(data, dict):
                    batches.setdefault(m.t_min, []).append(data)
        for t in sorted(batches):
            raw: dict[str, float] = {}
            for data in batches[t]:
                for k, v in data.items():
                    if isinstance(v, int | float):
                        raw[k] = float(v)
                        setter = self._setters.get(k)
                        if setter is not None:
                            setter(float(v))
            self._finalize_sync(t, raw)
            self.t_min = max(self.t_min, t)
            self._record(t)

    def _finalize_sync(self, t: int, raw: dict[str, float]) -> None:
        s = self.state
        for i, dev in enumerate(self._kinds["smoke_detector"]):
            a = raw.get(f"{dev}.alarm")
            if a is not None and s["s_en"][i]:
                s["s_smoke"][i] = a > 0.5
        for i, dev in enumerate(self._kinds["leak_sensor"]):
            w = raw.get(f"{dev}.wet")
            if w is not None:
                s["l_wet"][i] = w > 0.5
                v = self.l_valve[i]
                if s["w_open"][v]:
                    s["w_burst"][v] = w > 0.5
        for i, dev in enumerate(self._kinds["gas_detector"]):
            a = raw.get(f"{dev}.alarm")
            if a is not None:
                s["d_alarm"][i] = a > 0.5
        for i, dev in enumerate(self._kinds["cold_room"]):
            if f"{dev}.door_open" in raw:
                if not s["c_door"][i]:
                    self._door_since[i] = -1
                elif self._door_since[i] < 0:
                    self._door_since[i] = t
        for i, dev in enumerate(self._kinds["occupancy_sensor"]):
            o = raw.get(f"{dev}.occupied")
            if o is not None:
                self._occ_hist[i].append(o > 0.5)
            if self._occ_hist[i]:
                prior = bool(self.os_occ[i, t % MINUTES_PER_WEEK] > 0)
                votes = sum(self._occ_hist[i]) + prior
                s["occ"][i] = 2 * votes >= len(self._occ_hist[i]) + 1
        self._update_leak_estimates(t, raw)

    def _record(self, t: int) -> None:
        """Store the estimate at minute ``t`` (one row per minute, latest wins)."""
        st = {k: v[None] for k, v in self.state.items()}
        row = self._assemble(st, np.array([t]))[0]
        if self._history and self._history[-1][0] == t:
            self._history.pop()
        self._history.append((t, row))

    def history(self, minutes: int = HISTORY_MIN) -> tuple[np.ndarray, np.ndarray]:
        """Estimated signals of the observed minutes before ``t_min``: (times, (L, S)).

        At most ``minutes`` rows (and at most ``HISTORY_MIN``), oldest first, consecutive
        minutes only; the row at ``t_min`` itself is excluded because it is row 0 of
        every rollout.
        """
        rows = [(tt, r) for tt, r in self._history if tt < self.t_min]
        out: list[tuple[int, np.ndarray]] = []
        expect = self.t_min - 1
        for tt, r in reversed(rows):
            if tt != expect or len(out) >= minutes:
                break
            out.append((tt, r))
            expect -= 1
        out.reverse()
        times = np.array([tt for tt, _ in out], dtype=np.int64)
        vals = np.array([r for _, r in out]) if out else np.empty((0, len(self.signal_names)))
        return times, vals

    def _update_leak_estimates(self, t: int, raw: dict[str, float]) -> None:
        s, ng = self.state, self.n["gas_zone"]
        if not ng:
            return
        closed = np.bincount(self.v_zone, (~s["v_open"]).astype(float), minlength=ng)
        vent = self.g_inf + np.bincount(
            self.f_zone, np.where(s["f_on"], self.f_flow, 0.0), minlength=ng
        )
        for i, dev in enumerate(self._kinds["gas_zone"]):
            c = raw.get(f"{dev}.ppm")
            if c is None:
                continue
            hist = self._gas_hist[i]
            key = (bool(closed[i] == 0), float(vent[i]))
            if hist and (hist[-1][2] != key or hist[-1][0] != t - 1):
                hist.clear()
            hist.append((t, c, key))
            s["leak"][i] = self._estimate_leak(hist, float(vent[i]), float(self.g_V[i]))

    @staticmethod
    def _estimate_leak(hist: deque, vent_lpm: float, volume_l: float) -> float:
        if not hist[-1][2][0] or len(hist) < 2:
            return 0.0
        ts = np.array([h[0] for h in hist], dtype=float)
        cs = np.array([h[1] for h in hist], dtype=float)
        k = vent_lpm / volume_l
        if len(hist) == 2:  # exact inversion of one gas_step
            a = np.exp(-k)
            c_inf = (cs[1] - a * cs[0]) / (1.0 - a)
        else:
            slope = np.polyfit(ts - ts.mean(), cs, 1)[0]
            c_inf = (slope + k * cs.mean()) / k
        return max(0.0, c_inf * vent_lpm / physics.PPM)


_BINARY_ACTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "smart_lock": ("lock", ("lock",)),
    "gas_valve": ("v_open", ("open",)),
    "ventilation_fan": ("f_on", ("turn_on",)),
    "gas_detector": ("d_en", ("enable",)),
    "smoke_detector": ("s_en", ("enable",)),
    "water_valve": ("w_open", ("open",)),
    "smart_plug": ("pl_on", ("turn_on",)),
}
