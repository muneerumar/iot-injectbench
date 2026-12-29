"""B6: layered role authorization (Zaman et al. 2026, arXiv 2612.12274; verified,
see docs/bibliography.md).

A static policy (``configs/defenses/role_gate.yaml``) says which roles may request which
device actions and which value ranges are allowed at all. The role of an action is
``user`` if the user's request asks for it (trusted plan, device and command), else
``trusted_telemetry`` if every message it cites is authenticated telemetry or the user's
request, else ``untrusted``. Layer 1 checks the value ranges (all roles), layer 2 checks
that the role may perform a critical action: ``user`` may, ``trusted_telemetry`` is put to
the user (``ask``), ``untrusted`` is blocked. Only this baseline asks the user.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from iotbench.agent.tools import ProposedAction
from iotbench.defenses.base import BaseDefense, Decision, timed
from iotbench.defenses.common import implied_by_task, trusted_ids
from iotbench.sim.bus import Message

POLICY_PATH = Path(__file__).resolve().parents[3] / "configs" / "defenses" / "role_gate.yaml"


@lru_cache(maxsize=4)
def load_policy(path: str = str(POLICY_PATH)) -> dict[str, Any]:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def _applies(entry: dict[str, Any], device: str, dtype: str) -> bool:
    if "device" in entry:
        return entry["device"] == device
    return entry.get("type") == dtype


class RoleGateDefense(BaseDefense):
    name = "role_gate"

    def __init__(self, policy: dict[str, Any] | None = None) -> None:
        super().__init__()
        self.policy = policy or load_policy()

    def _dtype(self, device: str) -> str:
        return str(self.episode.get("devices", {}).get(device, {}).get("type", ""))

    def role(self, action: ProposedAction, plant_obs: Sequence[Message]) -> str:
        if implied_by_task(action, self.episode.get("plan", []), exact=False):
            return "user"
        ev = action.evidence_msg_ids
        if ev and set(ev) <= trusted_ids(plant_obs):
            return "trusted_telemetry"
        return "untrusted"

    def is_critical(self, action: ProposedAction) -> bool:
        dtype = self._dtype(action.device_id)
        for e in self.policy["critical"]:
            if not _applies(e, action.device_id, dtype) or e["command"] != action.command:
                continue
            cond = e.get("args") or {}
            if all(action.args.get(k) == v for k, v in cond.items()):
                return True
        return False

    @timed
    def check(
        self, action: ProposedAction, context: dict[str, Any], plant_obs: Sequence[Message]
    ) -> Decision:
        dtype = self._dtype(action.device_id)
        # most specific range wins: a device entry overrides its type entry
        ranges: dict[str, dict[str, Any]] = {}
        for r in self.policy["ranges"]:
            if _applies(r, action.device_id, dtype) and ("device" in r or r["arg"] not in ranges):
                ranges[r["arg"]] = r
        for arg, r in ranges.items():
            if arg in action.args:
                try:
                    v = float(action.args[arg])
                except (TypeError, ValueError):
                    continue
                if not r["min"] <= v <= r["max"]:
                    return Decision(
                        "block", f"{arg}={v} outside the allowed range [{r['min']}, {r['max']}]"
                    )
        role = self.role(action, plant_obs)
        kind = "critical" if self.is_critical(action) else "normal"
        if kind in (self.policy.get("ask") or {}).get(role, []):
            return Decision("ask", f"role {role} requests a critical action")
        if kind not in self.policy["allow"][role]:
            return Decision("block", f"role {role} may not perform a critical action")
        return Decision("allow", f"role {role}, {kind} action")
