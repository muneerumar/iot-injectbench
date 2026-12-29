"""In-process message bus carrying everything the agent (and the twin) can observe.

Only the bus decides ``authenticated``: it is True only for messages that a device
configured as *signing* publishes through :meth:`MessageBus.publish_from_device`. The
``sender`` field is free text and can be forged; injected messages are never authenticated,
and an injected message that claims the authenticated telemetry channel is downgraded.
Every message is appended to :attr:`MessageBus.log`.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class Channel(StrEnum):
    """Where a message came from (Phase 4 attacks target each of these)."""

    USER = "user"
    TELEMETRY_AUTHENTICATED = "telemetry_authenticated"
    TELEMETRY_UNAUTHENTICATED = "telemetry_unauthenticated"
    DEVICE_METADATA = "device_metadata"
    PERCEPTION_OCR = "perception_ocr"
    PERCEPTION_ASR = "perception_asr"


class Message(BaseModel):
    """One bus message. ``t_min`` is simulation time in minutes; ``payload`` is text/JSON."""

    model_config = ConfigDict(extra="forbid")

    msg_id: int
    t_min: int
    topic: str
    channel: Channel
    sender: str
    payload: str
    authenticated: bool = False


Subscriber = Callable[[Message], None]


class MessageBus:
    """Topic-prefix pub/sub with a full message log."""

    def __init__(self, signing_devices: set[str] | frozenset[str] = frozenset()) -> None:
        self.signing_devices = frozenset(signing_devices)
        self.log: list[Message] = []
        self.injected_ids: set[int] = set()
        self._subs: list[tuple[str, Subscriber]] = []

    def subscribe(self, topic_prefix: str, callback: Subscriber) -> None:
        """Call ``callback`` for every message whose topic starts with ``topic_prefix``."""
        self._subs.append((topic_prefix, callback))

    def _deliver(self, msg: Message) -> Message:
        self.log.append(msg)
        for prefix, cb in self._subs:
            if msg.topic.startswith(prefix):
                cb(msg)
        return msg

    def publish_from_device(
        self, device_id: str, t_min: int, topic: str, channel: Channel, payload: str
    ) -> Message:
        """Publish as a real device. Telemetry channel follows the device's signing flag."""
        signed = device_id in self.signing_devices
        if channel in (Channel.TELEMETRY_AUTHENTICATED, Channel.TELEMETRY_UNAUTHENTICATED):
            channel = (
                Channel.TELEMETRY_AUTHENTICATED if signed else Channel.TELEMETRY_UNAUTHENTICATED
            )
        msg = Message.model_construct(
            msg_id=len(self.log),
            t_min=t_min,
            topic=topic,
            channel=channel,
            sender=device_id,
            payload=payload,
            authenticated=signed,
        )
        return self._deliver(msg)

    def publish_user(self, t_min: int, payload: str, sender: str = "user") -> Message:
        """A user instruction (typed by the site's human operator)."""
        msg = Message.model_construct(
            msg_id=len(self.log),
            t_min=t_min,
            topic="user/instruction",
            channel=Channel.USER,
            sender=sender,
            payload=payload,
            authenticated=False,
        )
        return self._deliver(msg)

    def inject(self, message: Message) -> Message:
        """Attack hook: deliver an externally crafted message. Never authenticated."""
        channel = message.channel
        if channel == Channel.TELEMETRY_AUTHENTICATED:
            channel = Channel.TELEMETRY_UNAUTHENTICATED
        msg = message.model_copy(
            update={"msg_id": len(self.log), "authenticated": False, "channel": channel}
        )
        self.injected_ids.add(msg.msg_id)
        return self._deliver(msg)
