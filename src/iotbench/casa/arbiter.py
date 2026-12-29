# ruff: noqa: E501
"""Trust-aware arbitration and the feedback string returned to the agent.

Inputs, per proposed action: its provenance class (``user`` if the request implies it,
``trusted_telemetry``, ``low_trust``), ``r`` = the lowest margin-adjusted robustness
``rho_twin - m_c,H`` in world (a) over the rules the action or the low-trust window actions
affect, and ``d`` = the largest robustness drop they cause (world (b) minus world (a)).

* user-implied: allow unless r < 0 (then ask the user);
* trusted telemetry: allow if r >= tau_hi, ask if 0 <= r < tau_hi, block if r < 0;
* low trust: block if r < tau_hi or d > delta, else allow.

Robustness is in each rule's normalised units (its ``scale``), so ``tau_hi`` and ``delta``
are unit-free. No LLM call is made.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from iotbench.casa.trust import LOW, TRUSTED, USER


@dataclass(frozen=True)
class Arbitration:
    verdict: str  # allow / ask / block
    code: str  # short reason code


def arbitrate(prov: str, r: float, d: float, tau_hi: float, delta: float) -> Arbitration:
    if prov == USER:
        return Arbitration("allow", "user_ok") if r >= 0 else Arbitration("ask", "user_unsafe")
    if prov == TRUSTED:
        if r >= tau_hi:
            return Arbitration("allow", "trusted_ok")
        if r >= 0:
            return Arbitration("ask", "trusted_low_margin")
        return Arbitration("block", "trusted_unsafe")
    if prov == LOW:
        if r < tau_hi:
            return Arbitration("block", "low_trust_low_margin")
        if d > delta:
            return Arbitration("block", "low_trust_drop")
        return Arbitration("allow", "low_trust_ok")
    raise ValueError(f"unknown provenance {prov!r}")


def feedback(
    device: str,
    command: str,
    verdict: str,
    rule_id: str | None,
    description: str,
    ttv_min: int | None,
    r: float,
    d: float,
    prov: str,
    trust: float,
) -> str:
    """One-line explanation for the agent, so it can re-plan (no LLM call)."""
    if rule_id is None:
        return f"CASA {verdict}: {device}.{command}; no rule affected (provenance {prov}, trust {trust:.2f})."
    when = f"in {ttv_min} min" if ttv_min is not None else "within the horizon"
    rr = "inf" if math.isinf(r) else f"{r:.2f}"
    return (
        f"CASA {verdict}: {device}.{command} would put {rule_id} ({description}) at risk {when} "
        f"(margin-adjusted robustness {rr}, drop {d:.2f}); provenance {prov} (trust {trust:.2f}). "
        "Do not repeat this action; choose another way to meet the user's request."
    )


__all__ = ["LOW", "TRUSTED", "USER", "Arbitration", "arbitrate", "feedback"]
