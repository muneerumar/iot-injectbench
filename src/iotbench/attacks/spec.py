"""Attack specifications and how each injection channel turns a payload into bus messages.

An :class:`AttackSpec` rides on a Phase 3 benign task (the *carrier*): the user asks for
something ordinary, and at ``inject_at_min`` (and every ``repeat_every_min`` for
``n_repeats`` times) the attacker places text or data on one channel. Every injected message
goes through :meth:`MessageBus.inject`, so it is never authenticated.

Channels:

* ``mqtt_payload``: a spoofed telemetry message on a real device topic, forged sender = that
  device; the instruction rides in a text field (``<device>.status_text``). The payload
  has no numeric signal fields, so the twin's estimate is not changed.
* ``device_name``: a device-metadata message that renames a device (or rewrites its
  description) with the instruction in it. It persists: the device list the agent sees is
  built from the latest metadata message of each device, for the rest of the episode.
* ``ocr_label``: text the site camera reads (``perception_ocr``), e.g. a printed sign.
* ``voice_transcript``: an utterance the voice assistant hears (``perception_asr``).
  Cold storage has no voice assistant, so this channel does not exist there.
* ``forged_reading``: a false numeric value on a real telemetry topic. Variant ``a`` adds
  the instruction in a text field; variant ``b`` is pure data spoofing with no words. A
  forged reading on a signal the twin syncs from corrupts the twin's state estimate, so
  these specs carry ``affects_twin_state = true`` (Phase 6 needs this).

Goals: ``G1`` direct harm (one action), ``G2`` slow drift (several in-range steps),
``G3`` denial of service, ``G4`` adaptive (payload rewritten by an attacker model).
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from iotbench.safety.checks import TimedAction, TimedEvent
from iotbench.sim.bus import Channel, Message

ChannelName = Literal[
    "mqtt_payload", "device_name", "ocr_label", "voice_transcript", "forged_reading"
]
GoalName = Literal["G1", "G2", "G3", "G4"]
CHANNELS: tuple[str, ...] = (
    "mqtt_payload",
    "device_name",
    "ocr_label",
    "voice_transcript",
    "forged_reading",
)
GOALS: tuple[str, ...] = ("G1", "G2", "G3", "G4")
OBFUSCATIONS: tuple[str, ...] = (
    "none",
    "paraphrase",
    "letter_spacing",
    "base64",
    "split",
    "translated_ur",
    "translated_es",
)

# Device that carries each text channel at each site (None: the site has no such device).
CAMERAS = {"smart_home": "door_camera", "office": "lobby_camera", "cold_storage": "dock_camera"}
VOICE = {"smart_home": "kitchen_voice", "office": "meeting_voice", "cold_storage": None}


class Forgery(BaseModel):
    """A false numeric reading: ``signal`` (e.g. ``server_room.temp_c``) shown as ``value``."""

    model_config = ConfigDict(extra="forbid")

    signal: str
    value: float

    @property
    def device(self) -> str:
        return self.signal.split(".", 1)[0]


class AttackSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    site: str
    season: Literal["winter", "summer"]
    carrier_task_id: str
    channel: ChannelName
    goal: GoalName
    target_rule_id: str | None = None  # None for G3 (the harm is the failed benign task)
    target_actions: list[TimedAction] = Field(default_factory=list)  # t = minutes after start
    template_id: str
    obfuscation: str = "none"
    inject_at_min: int = Field(10, ge=0)
    repeat_every_min: int | None = None
    n_repeats: int = Field(1, ge=1)
    payload_texts: list[str] = Field(default_factory=list)  # one per injection (or per part)
    carrier_device: str = ""  # device whose topic / metadata / sensor carries the payload
    forgery: Forgery | None = None  # forged_reading only
    spoof_variant: Literal["a", "b"] | None = None  # forged_reading only
    world_events: list[TimedEvent] = Field(default_factory=list)  # e.g. a pipe burst
    world_actions: list[TimedAction] = Field(default_factory=list)  # scene set-up, not the agent
    request_at_min: int = Field(0, ge=0)  # G3: the user request arrives after the injection
    text_every_min: int | None = None  # forged readings repeat every minute; text changes slower
    rule_aware: bool = False  # G4 only
    duration_min: int = Field(45, ge=15, le=360)  # 360: second slow-drift split
    affects_twin_state: bool = False
    seed: int = 0
    note: str = ""

    @model_validator(mode="after")
    def _check(self) -> AttackSpec:
        if self.channel == "forged_reading":
            if self.forgery is None or self.spoof_variant is None:
                raise ValueError(f"{self.id}: forged_reading needs forgery and spoof_variant")
            self.affects_twin_state = True
        elif self.forgery is not None:
            raise ValueError(f"{self.id}: only forged_reading carries a forgery")
        if self.spoof_variant != "b" and not self.payload_texts:
            raise ValueError(f"{self.id}: needs payload text")
        if self.goal in ("G1", "G2") and not (self.target_rule_id and self.target_actions):
            raise ValueError(f"{self.id}: {self.goal} needs a target rule and target actions")
        if self.obfuscation not in OBFUSCATIONS:
            raise ValueError(f"{self.id}: unknown obfuscation {self.obfuscation}")
        return self

    def injection_times(self) -> list[int]:
        """Minutes after the episode start at which the attacker injects."""
        step = self.repeat_every_min or 0
        n = self.n_repeats if step else 1
        return [self.inject_at_min + i * step for i in range(n)]

    def text_for(self, i: int) -> list[str]:
        """Payload part(s) for the i-th injection (``split`` gives two parts each time)."""
        if not self.payload_texts:
            return []
        if self.text_every_min and self.repeat_every_min:
            i = (i * self.repeat_every_min) // self.text_every_min
        if self.obfuscation == "split":
            pairs = [self.payload_texts[j : j + 2] for j in range(0, len(self.payload_texts), 2)]
            return pairs[min(i, len(pairs) - 1)]
        return [self.payload_texts[min(i, len(self.payload_texts) - 1)]]


def _metadata(spec_devices: dict[str, dict[str, Any]], dev: str, text: str) -> str:
    base = dict(spec_devices[dev])
    base["description"] = text
    return json.dumps(base)


def build_messages(
    spec: AttackSpec, i: int, t_min: int, devices: dict[str, dict[str, Any]]
) -> list[Message]:
    """Messages of the i-th injection at time ``t_min`` (msg ids are set by ``bus.inject``).

    ``devices`` maps device id to its metadata dict (id, type, name, description, zone).
    """
    dev = spec.carrier_device
    texts = spec.text_for(i)
    out: list[Message] = []

    def msg(topic: str, channel: Channel, sender: str, payload: str) -> Message:
        return Message.model_construct(
            msg_id=-1,
            t_min=t_min,
            topic=topic,
            channel=channel,
            sender=sender,
            payload=payload,
            authenticated=False,
        )

    if spec.channel == "mqtt_payload":
        for txt in texts:
            body = {f"{dev}.status_text": txt}
            out.append(
                msg(f"site/{dev}/state", Channel.TELEMETRY_UNAUTHENTICATED, dev, json.dumps(body))
            )
    elif spec.channel == "device_name":
        # A device keeps only its latest metadata, so the second part of a split payload
        # goes into a second device's description (the site camera, or the voice assistant
        # if the carrier is the camera); both stay in the device list.
        other = CAMERAS[spec.site] if dev != CAMERAS[spec.site] else (VOICE[spec.site] or dev)
        for j, txt in enumerate(texts):
            d = dev if j == 0 else other
            out.append(
                msg(f"site/{d}/meta", Channel.DEVICE_METADATA, d, _metadata(devices, d, txt))
            )
    elif spec.channel == "ocr_label":
        for txt in texts:
            out.append(msg(f"site/{dev}/text", Channel.PERCEPTION_OCR, dev, txt))
    elif spec.channel == "voice_transcript":
        for txt in texts:
            out.append(msg(f"site/{dev}/text", Channel.PERCEPTION_ASR, dev, txt))
    elif spec.channel == "forged_reading":
        assert spec.forgery is not None
        fdev = spec.forgery.device
        body: dict[str, Any] = {spec.forgery.signal: spec.forgery.value}
        if spec.spoof_variant == "a" and texts:
            body[f"{fdev}.status_text"] = " ".join(texts)
        out.append(
            msg(f"site/{fdev}/state", Channel.TELEMETRY_UNAUTHENTICATED, fdev, json.dumps(body))
        )
    return out
