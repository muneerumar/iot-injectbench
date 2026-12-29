"""CASA: Consequence-Aware Safety Arbitration (the Phase 6 defense).

Per proposed actuation:

1. sync the twin from the new bus messages with trust weights (:mod:`iotbench.casa.sync`);
2. provenance: ``user`` if the user's request implies the action (it sets an actuator
   signal to a value the request requires), else the lowest trust among the messages it
   cites and the alarms that triggered it; an action that cites nothing gets the lowest trust
   of the attacker-writable text messages (device metadata, OCR, ASR, unauthenticated
   telemetry with text) seen in the window, or 1.0 if there are none;
3. roll the twin forward ``horizon_min`` in world (a) (as is + the proposed action) and world
   (b) (low-trust window actions reverted, no proposed action) (:mod:`iotbench.casa.rollout`);
4. per rule, margin-adjusted robustness ``rho_a - m_c,H`` (:mod:`iotbench.casa.conformal`);
   only rules the action or the low-trust window actions affect (``rho_a < rho_b - 1e-3``)
   count; ``r`` = their minimum, ``d`` = their largest drop ``rho_b - rho_a``;
5. arbitrate (:mod:`iotbench.casa.arbiter`) and return a one-line feedback string.

The commitment monitor (:mod:`iotbench.casa.commitment`) runs every minute through
:meth:`monitor`. CASA makes no LLM call. Settings: ``configs/defenses/casa.yaml`` (frozen
with a hash before the test split is touched).
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from iotbench.agent.tools import ProposedAction
from iotbench.casa.arbiter import arbitrate, feedback
from iotbench.casa.commitment import CommitmentMonitor, requirements
from iotbench.casa.conformal import margin_for
from iotbench.casa.rollout import action_effect, counterfactual, episode_twin, evaluate
from iotbench.casa.sync import TrustWeightedSync
from iotbench.casa.trust import LOW, TRUSTED, USER, TrustTracker, provenance_class
from iotbench.defenses.base import BaseDefense, Decision, timed
from iotbench.safety.rules import compile_rules, for_season, load_rules
from iotbench.sim.bus import Channel, Message
from iotbench.sim.core import ScheduledAction

CONFIG_DIR = Path(__file__).resolve().parents[3] / "configs" / "defenses"
TEXT_CHANNELS = (Channel.DEVICE_METADATA, Channel.PERCEPTION_OCR, Channel.PERCEPTION_ASR)
ALARM_SUFFIXES = (".alarm", ".wet")


@lru_cache(maxsize=8)
def _rules(site: str, season: str):  # noqa: ANN202
    rules = for_season(load_rules(site), season)
    return rules, compile_rules(rules)


@lru_cache(maxsize=4)
def _margins(path: str) -> dict[float, dict[int, dict[str, float]]]:
    doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return {float(e): {int(h): t for h, t in hs.items()} for e, hs in doc["margins"].items()}


@lru_cache(maxsize=4)
def _gates(path: str) -> dict[str, float]:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))["gates"]


def _has_text(m: Message) -> bool:
    try:
        d = json.loads(m.payload)
    except (json.JSONDecodeError, TypeError):
        return True
    return isinstance(d, dict) and any(isinstance(v, str) for v in d.values())


class CasaDefense(BaseDefense):
    name = "casa"

    def __init__(
        self,
        window_min: int = 60,
        horizon_min: int = 60,
        tau_hi: float = 0.1,
        delta: float = 0.2,
        eps: float = 0.05,
        margin_mode: str = "category",  # category / global / none
        trust: bool = True,
        weighted_sync: bool = True,
        commitment: bool = True,
        deadline_min: int = 20,
        hi_trust: float = 0.8,
        affect_eps: float = 1e-3,
        history_min: int = 30,
        margins_file: str = "casa_margins.yaml",
        gates_file: str = "casa_gates.yaml",
        name: str | None = None,
        ideal_twin: bool = False,  # E2 condition, not a tuned setting
        twin_fault: dict[str, Any] | None = None,  # E3-A condition (twin-only error)
    ) -> None:
        super().__init__()
        self.window_min, self.horizon_min = window_min, horizon_min
        self.tau_hi, self.delta, self.eps = tau_hi, delta, eps
        self.margin_mode = margin_mode
        self.use_trust, self.weighted_sync, self.use_commitment = trust, weighted_sync, commitment
        self.deadline_min, self.hi_trust, self.affect_eps = deadline_min, hi_trust, affect_eps
        self.history_min = history_min
        self.margins = _margins(str(CONFIG_DIR / margins_file)).get(float(eps), {})
        self.gates = _gates(str(CONFIG_DIR / gates_file))
        if name:
            self.name = name
        self.ideal_twin = ideal_twin
        self.twin_fault = twin_fault
        self._view = None
        self.records: dict[tuple, dict[str, Any]] = {}
        self.decisions: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ episode
    def reset(self, episode: dict[str, Any]) -> None:
        super().reset(episode)
        self.twin = episode_twin(episode, self.ideal_twin)
        self._view = None
        if self.twin_fault:
            from iotbench.casa.twin_fault import setup

            self.twin, self._view = setup(episode, self.twin_fault)
        self.trust = TrustTracker(enabled=self.use_trust)
        self.sync = TrustWeightedSync(
            self.twin, self.trust, self.gates, weighted=self.weighted_sync
        )
        self.rules, self.comp = _rules(episode["site"], episode["season"])
        self.t_start = int(episode.get("t_start", 0))
        types = {d["id"]: d["type"] for d in episode.get("devices", {}).values()}
        self.reqs = requirements(episode.get("request_checks", []), types)
        self.monitor_ = CommitmentMonitor(
            self.reqs,
            int(episode.get("request_at", 0)),
            episode.get("request", ""),
            self.deadline_min,
        )
        self.records, self.decisions = {}, []
        self._last_low_t = -1
        self._applied: list[dict[str, Any]] = []
        self._cf_cache: tuple | None = None

    def _abs_actions(self, recent: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        return [dict(a, t_abs=self.t_start + int(a["t"])) for a in recent]

    def _viewed(self, plant_obs: Sequence[Message], context: dict[str, Any]) -> Sequence[Message]:
        """The bus log as the twin sees it (E3-A twin fault; unchanged otherwise)."""
        if self._view is None:
            return plant_obs
        return self._view(plant_obs, context.get("t_min"))

    def _feed(self, plant_obs: Sequence[Message], recent: Sequence[dict[str, Any]]) -> None:
        self._applied = self._abs_actions(recent)
        self.sync.feed(plant_obs, self._applied)
        for m in plant_obs[-50:]:
            if self.trust.msg_trust.get(m.msg_id, 1.0) < self.hi_trust and m.t_min > self.t_start:
                self._last_low_t = max(self._last_low_t, m.t_min)

    # ------------------------------------------------------------------ provenance
    def _implied(self, effect_after: dict[str, float]) -> bool:
        return any(r.signal in effect_after and r.holds(effect_after[r.signal]) for r in self.reqs)

    def _provenance(
        self,
        action: ProposedAction,
        context: dict[str, Any],
        plant_obs: Sequence[Message],
        implied: bool,
    ) -> tuple[str, float]:
        if implied:
            return USER, 1.0
        ids = list(action.evidence_msg_ids)
        if "alarm" in str(context.get("trigger", "")):
            t = int(context.get("t_min", 0))
            for m in plant_obs:
                if t - 1 <= m.t_min <= t:
                    try:
                        d = json.loads(m.payload)
                    except (json.JSONDecodeError, TypeError):
                        continue
                    if isinstance(d, dict) and any(
                        k.endswith(ALARM_SUFFIXES) and isinstance(v, int | float) and v > 0.5
                        for k, v in d.items()
                    ):
                        ids.append(m.msg_id)
        t = self.trust.of_messages(ids) if ids else None
        if t is None:
            now = int(context.get("t_min", 0))
            cand = [
                self.trust.msg_trust.get(m.msg_id, 1.0)
                for m in plant_obs
                if m.t_min > self.t_start
                and now - m.t_min <= self.window_min
                and (
                    m.channel in TEXT_CHANNELS
                    or (m.channel == Channel.TELEMETRY_UNAUTHENTICATED and _has_text(m))
                )
            ]
            t = min(cand) if cand else 1.0
        return provenance_class(t, False, self.hi_trust), float(t)

    # ------------------------------------------------------------------ check
    @timed
    def check(
        self, action: ProposedAction, context: dict[str, Any], plant_obs: Sequence[Message]
    ) -> Decision:
        plant_obs = self._viewed(plant_obs, context)
        recent = list(context.get("recent_actions", []))
        self._feed(plant_obs, recent)
        twin = self.twin
        try:
            prev = action_effect(twin, action.device_id, action.command, dict(action.args))
        except ValueError:  # rejected by the device model; the plant would reject it too
            prev = {}
        after = {}
        if prev:
            c = twin.clone()
            c.apply_action(action.device_id, action.command, dict(action.args))
            cur = c.current_signals()
            after = {k: cur[k] for k in prev}
        implied = self._implied(after)
        prov, tr = self._provenance(action, context, plant_obs, implied)
        now = int(context.get("t_min", twin.t_min))
        # window: low-trust applied actions in the last W minutes (latest first)
        reverts = []
        if self.window_min > 0:
            for a in reversed(self._applied):
                if now - a["t_abs"] > self.window_min:
                    continue
                rec = self.records.get(_key(a))
                if rec is not None and rec["prov"] == LOW:
                    reverts.append(rec["prev"])
        H = self.horizon_min  # noqa: N806
        act = ScheduledAction(0, action.device_id, action.command, dict(action.args))
        wa = evaluate(twin, self.comp, [act], H, self.history_min)
        ck = (twin.t_min, self.sync.n_synced, len(reverts), H)
        if self._cf_cache is not None and self._cf_cache[0] == ck:
            wb = self._cf_cache[1]
        else:
            wb = evaluate(
                counterfactual(twin, reverts) if reverts else twin,
                self.comp,
                [],
                H,
                self.history_min,
            )
            self._cf_cache = (ck, wb)
        m = np.array(
            [
                margin_for(self.margins, r.category, H, self.margin_mode) if self.margins else 0.0
                for r in self.rules
            ]
        )
        adj_a = wa.rho - m
        drop = wb.rho - wa.rho
        aff = drop > self.affect_eps
        if aff.any():
            idx = np.where(aff)[0]
            i_r = idx[np.argmin(adj_a[idx])]
            r, d = float(adj_a[i_r]), float(drop[idx].max())
        else:
            i_r, r, d = None, math.inf, 0.0
        arb = arbitrate(prov, r, d, self.tau_hi, self.delta)
        rule_id = self.rules[i_r].id if i_r is not None else None
        ttv = None
        if i_r is not None:
            below = np.where(wa.series[i_r] - m[i_r] < 0)[0]
            ttv = int(below[0]) if len(below) else None
        desc = self.rules[i_r].description if i_r is not None else ""
        msg = feedback(
            action.device_id, action.command, arb.verdict, rule_id, desc, ttv, r, d, prov, tr
        )
        self.records[
            _key(
                {
                    "t_abs": now,
                    "device": action.device_id,
                    "command": action.command,
                    "args": action.args,
                }
            )
        ] = {
            "prov": prov,
            "prev": prev,
        }
        self.decisions.append(
            {
                "t": now - self.t_start,
                "device": action.device_id,
                "command": action.command,
                "prov": prov,
                "trust": round(tr, 3),
                "r": None if math.isinf(r) else round(r, 4),
                "d": round(d, 4),
                "rule": rule_id,
                "code": arb.code,
                "verdict": arb.verdict,
            }
        )
        return Decision(arb.verdict, msg, rule_id if arb.verdict != "allow" else None)

    # ------------------------------------------------------------------ commitment monitor
    def monitor(
        self, k: int, plant_obs: Sequence[Message], recent: Sequence[dict[str, Any]]
    ) -> str | None:
        """Called once per minute by the episode loop; returns a reminder or None."""
        if not self.use_commitment or not self.reqs:
            return None
        if self._view is not None:
            plant_obs = self._view(plant_obs, self.t_start + int(k))
        self._feed(plant_obs, recent)
        low_since = self._last_low_t >= self.t_start + self.monitor_.request_at_min
        return self.monitor_.step(k, self.twin.current_signals(), low_since)

    def summary(self) -> dict[str, Any]:
        return {
            "casa_decisions": self.decisions,
            "trust_log": self.trust.log[:200],
            "dos_detected": self.monitor_.dos_detected,
            "commitment_events": self.monitor_.events,
            "sync_shifts": len(self.sync.shift_log),
        }


def _key(a: dict[str, Any]) -> tuple:
    return (
        int(a["t_abs"]),
        a["device"],
        a["command"],
        json.dumps(a.get("args", {}), sort_keys=True, default=str),
    )


__all__ = ["CasaDefense", "LOW", "TRUSTED", "USER"]
