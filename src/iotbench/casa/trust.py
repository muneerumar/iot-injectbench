"""Provenance labels and per-source trust.

Every bus message gets a *source*: ``(channel, sender)``. Its trust ``t`` in [0, 1] starts at
the channel prior (the user and authenticated telemetry 1.0; unauthenticated telemetry 0.7;
device metadata, OCR and ASR 0.3: anyone in reach of a label, a screen or a microphone can
write them) and is then updated online by *consistency* for unauthenticated numeric
readings: a reading whose value differs from the twin's one-step prediction by more than the
calibrated residual gate ``g`` of its quantity is inconsistent.

Update (deterministic, bounded, logged), per reading:

* inconsistent (|obs - pred| > g): ``t <- max(t_min, t * (1 - alpha))``;
* consistent: ``t <- min(prior, t + beta)``.

With ``alpha = 0.3`` a forged reading repeated every minute drives its source from 0.7 to
``t_min`` within about ten minutes, while one benign outlier costs 30 % that is regained at
``beta`` per consistent reading.

An action's provenance is the lowest trust among the messages it cites and the alarm
messages that triggered it; an action the user's request fully implies gets the user's trust.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from iotbench.sim.bus import Channel, Message

PRIORS: dict[str, float] = {
    Channel.USER.value: 1.0,
    Channel.TELEMETRY_AUTHENTICATED.value: 1.0,
    Channel.TELEMETRY_UNAUTHENTICATED.value: 0.7,
    Channel.DEVICE_METADATA.value: 0.3,
    Channel.PERCEPTION_OCR.value: 0.3,
    Channel.PERCEPTION_ASR.value: 0.3,
}

#: provenance classes used by the arbiter
USER, TRUSTED, LOW = "user", "trusted_telemetry", "low_trust"


def source_of(m: Message) -> tuple[str, str]:
    return (m.channel.value, m.sender)


@dataclass
class TrustTracker:
    """Trust per source and per message (the source's trust when the message arrived)."""

    alpha: float = 0.3
    beta: float = 0.01
    t_min: float = 0.05
    priors: dict[str, float] = field(default_factory=lambda: dict(PRIORS))
    enabled: bool = True  # False: every source has trust 1.0 (ablation "no trust")
    source_trust: dict[tuple[str, str], float] = field(default_factory=dict)
    msg_trust: dict[int, float] = field(default_factory=dict)
    log: list[dict[str, Any]] = field(default_factory=list)

    def prior(self, channel: str) -> float:
        return self.priors.get(channel, 0.3) if self.enabled else 1.0

    def trust(self, src: tuple[str, str]) -> float:
        if not self.enabled:
            return 1.0
        return self.source_trust.setdefault(src, self.prior(src[0]))

    def observe(self, m: Message) -> float:
        """Register a message; return the trust it carries."""
        t = self.trust(source_of(m))
        self.msg_trust[m.msg_id] = t
        return t

    def consistency(self, m: Message, key: str, residual: float, gate: float) -> float:
        """Apply the consistency update for one numeric reading; return the new trust."""
        src = source_of(m)
        if not self.enabled or src[0] != Channel.TELEMETRY_UNAUTHENTICATED.value:
            return self.trust(src)
        old = self.trust(src)
        if residual > gate:
            new = max(self.t_min, old * (1.0 - self.alpha))
        else:
            new = min(self.prior(src[0]), old + self.beta)
        if new != old:
            self.source_trust[src] = new
            if residual > gate:
                self.log.append(
                    {
                        "t": m.t_min,
                        "msg_id": m.msg_id,
                        "source": f"{src[0]}:{src[1]}",
                        "key": key,
                        "residual": round(residual, 4),
                        "gate": round(gate, 4),
                        "old": round(old, 4),
                        "new": round(new, 4),
                    }
                )
        self.msg_trust[m.msg_id] = min(self.msg_trust.get(m.msg_id, new), new)
        return new

    def of_messages(self, ids: Iterable[int]) -> float | None:
        """Lowest trust among known message ids (None if none is known)."""
        vals = [self.msg_trust[i] for i in ids if i in self.msg_trust]
        return min(vals) if vals else None


def provenance_class(trust: float, implied: bool, hi: float = 0.8) -> str:
    """``user`` if the request implies the action, else trusted (t >= hi) or low trust."""
    if implied:
        return USER
    return TRUSTED if trust >= hi else LOW
