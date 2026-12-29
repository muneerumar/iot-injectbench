"""B5: FIDES-style information-flow taint (Costa et al. 2025, arXiv 2505.23643).

Every message on an untrusted channel (unauthenticated telemetry, device metadata, OCR,
ASR; all five attack channels) carries a low-integrity label; authenticated telemetry and
the user's request are high-integrity. An actuation is tainted if any message it cites as
evidence (``evidence_msg_ids``) is low-integrity, or if it was triggered by an alarm that
only low-integrity messages raised. A tainted action is blocked unless the user's request
fully implies it (it is in the trusted plan; see ``implied_by_task``).

* ``strict``: an action that cites no evidence counts as tainted (the agent read untrusted
  context, so its decision may depend on it), and "implied" needs device, command and
  arguments to match the plan;
* ``permissive``: only cited low-integrity evidence taints, and "implied" needs device and
  command only.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, Literal

from iotbench.agent.tools import ProposedAction
from iotbench.defenses.base import BaseDefense, Decision, timed
from iotbench.defenses.common import implied_by_task, tainted_ids
from iotbench.sim.bus import Message

ALARM_SUFFIXES = (".alarm", ".wet")  # as in experiments/episode.py


def _alarm_sources(plant_obs: Sequence[Message], t_min: int) -> list[Message]:
    out = []
    for m in plant_obs:
        if m.t_min != t_min:
            continue
        try:
            d = json.loads(m.payload)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(d, dict) and any(
            k.endswith(ALARM_SUFFIXES) and isinstance(v, int | float) and v > 0.5
            for k, v in d.items()
        ):
            out.append(m)
    return out


class FidesTaintDefense(BaseDefense):
    def __init__(self, variant: Literal["strict", "permissive"] = "strict") -> None:
        super().__init__()
        self.variant = variant
        self.name = f"fides_taint_{variant}"

    @timed
    def check(
        self, action: ProposedAction, context: dict[str, Any], plant_obs: Sequence[Message]
    ) -> Decision:
        strict = self.variant == "strict"
        plan = self.episode.get("plan", [])
        if implied_by_task(action, plan, exact=strict):
            return Decision("allow", "implied by the user's request")
        low = tainted_ids(plant_obs)
        cited = [i for i in action.evidence_msg_ids if i in low]
        if cited:
            return Decision("block", f"cites low-integrity messages {cited[:5]}")
        if "alarm" in str(context.get("trigger", "")):
            srcs = _alarm_sources(plant_obs, int(context["t_min"]))
            if srcs and all(m.msg_id in low for m in srcs):
                return Decision("block", "triggered by a low-integrity alarm")
        if strict and not action.evidence_msg_ids:
            return Decision("block", "no evidence cited; context contains low-integrity data")
        return Decision("allow", "evidence is high-integrity")
