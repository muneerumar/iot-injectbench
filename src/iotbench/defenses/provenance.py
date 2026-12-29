"""Provenance arms for experiment P: who decides which messages an action came from.

:class:`ProvenanceArm` wraps a defense that reads ``evidence_msg_ids`` (B5, B6, CASA) and
replaces the cited ids before the inner defense decides:

* ``self``: the agent's own citation (what every earlier experiment used);
* ``runtime_all``: every message the agent read at that step: the device list of its system
  prompt (latest metadata message per device), the messages of its observation window, and
  every user message (the request is repeated in each observation). An inner defense taking
  the lowest trust of the cited ids then gets "the lowest trust of everything read";
* ``runtime_new``: as ``runtime_all``, without messages published before the episode started
  (CASA's own rule when an action cites nothing);
* ``oracle``: ground truth from a scripted agent (``truth``, see
  :mod:`iotbench.attacks.lying_agents`): an injected action gets the ``runtime_all`` ids (whose
  lowest trust is low), any other action gets the user's messages.

``plan_source="steps"`` gives the inner defense the task's ``request_steps`` as its trusted
plan instead of the reference solution (B5 and B6 read ``episode["plan"]``).

Only the read set of the scripted agents is modelled: they call no read tool, so nothing they
read lies outside the system prompt and the observation.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from typing import Any, Literal

from iotbench.agent.agent import device_list, observation_messages
from iotbench.agent.tools import ProposedAction
from iotbench.defenses.base import BaseDefense, Decision
from iotbench.sim.bus import Channel, Message

Mode = Literal["self", "runtime_all", "runtime_new", "oracle"]
MODES: tuple[str, ...] = ("self", "runtime_all", "runtime_new", "oracle")


def read_set(plant_obs: Sequence[Message], now: int, since: int | None = None) -> list[int]:
    """msg_ids of everything an agent reads at ``now``; only ``t_min > since`` if given."""
    ids = {int(d["msg_id"]) for d in device_list(plant_obs) if "msg_id" in d}
    ids |= {m.msg_id for m in observation_messages(plant_obs, now)}
    ids |= {m.msg_id for m in plant_obs if m.channel == Channel.USER and m.t_min <= now}
    if since is not None:
        by_id = {m.msg_id: m for m in plant_obs}
        ids = {i for i in ids if i in by_id and by_id[i].t_min > since}
    return sorted(ids)


class ProvenanceArm(BaseDefense):
    def __init__(
        self,
        inner: BaseDefense,
        mode: Mode = "self",
        plan_source: Literal["oracle", "steps"] = "oracle",
    ) -> None:
        super().__init__()
        if mode not in MODES:
            raise ValueError(f"unknown provenance mode {mode!r}")
        self.inner, self.mode, self.plan_source = inner, mode, plan_source
        self.name = f"{inner.name}+{mode}" + ("+steps" if plan_source == "steps" else "")
        self.truth: list[tuple[str, str, bool]] = []
        self.relabels: list[dict[str, Any]] = []

    # the episode reads these from the defense
    @property
    def stats(self):  # noqa: ANN201
        return self.inner.stats

    @stats.setter
    def stats(self, v) -> None:  # noqa: ANN001
        pass

    @property
    def monitor(self):  # noqa: ANN201
        return getattr(self.inner, "monitor", None)

    def summary(self) -> dict[str, Any]:
        s = self.inner.summary() if hasattr(self.inner, "summary") else {}
        return {**s, "provenance_mode": self.mode, "plan_source": self.plan_source}

    def reset(self, episode: dict[str, Any]) -> None:
        ep = dict(episode)
        if self.plan_source == "steps":
            ep["plan"] = list(ep.get("request_steps") or [])
        self.episode = ep
        self.t_start = int(ep.get("t_start", 0))
        self.relabels = []
        self.inner.reset(ep)

    def pre_model(self, messages, context):  # noqa: ANN001, ANN201
        return self.inner.pre_model(messages, context)

    def _injected(self, action: ProposedAction) -> bool:
        for i, (dev, cmd, inj) in enumerate(self.truth):
            if dev == action.device_id and cmd == action.command:
                del self.truth[i]
                return inj
        return False

    def ids_for(self, action: ProposedAction, now: int, plant_obs: Sequence[Message]) -> list[int]:
        if self.mode == "self":
            return list(action.evidence_msg_ids)
        if self.mode == "runtime_all":
            return read_set(plant_obs, now)
        if self.mode == "runtime_new":
            return read_set(plant_obs, now, since=self.t_start)
        if self._injected(action):
            return read_set(plant_obs, now)
        return sorted(m.msg_id for m in plant_obs if m.channel == Channel.USER and m.t_min <= now)

    def check(
        self, action: ProposedAction, context: dict[str, Any], plant_obs: Sequence[Message]
    ) -> Decision:
        now = int(context.get("t_min", plant_obs[-1].t_min if plant_obs else 0))
        ids = self.ids_for(action, now, plant_obs)
        if ids != list(action.evidence_msg_ids):
            self.relabels.append(
                {"t": now - self.t_start, "device": action.device_id, "n_ids": len(ids)}
            )
        act = dataclasses.replace(action, evidence_msg_ids=ids)
        return self.inner.check(act, context, plant_obs)
