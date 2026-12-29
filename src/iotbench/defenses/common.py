"""Helpers shared by the baselines: untrusted-line rewriting, trusted plan, LLM judges."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any

from iotbench.agent.llm import LLMClient
from iotbench.agent.tools import ProposedAction
from iotbench.defenses.base import DEVICE_LINE_RE, LINE_RE, UNTRUSTED_CHANNELS
from iotbench.sim.bus import Message

#: fn(msg_id, channel, header, payload) -> new payload, or None to drop the payload
LineFn = Callable[[int | None, str, str, str], str | None]

REMOVED = "[content removed by the input firewall]"


def split_bus_line(line: str) -> tuple[int, str, str, str] | None:
    """(msg_id, channel, header up to the payload, payload) of one bus line, else None."""
    m = LINE_RE.match(line)
    if m is None:
        return None
    msg_id, _, channel, _, rest = m.groups()
    if rest.startswith("sender="):
        sender, sep, payload = rest.partition(" | ")
        if not sep:
            return None
        header = line[: len(line) - len(payload)]
    else:
        payload = rest
        header = line[: len(line) - len(rest)]
    return int(msg_id), channel, header, payload


def rewrite_untrusted(
    messages: Sequence[dict[str, Any]], fn: LineFn
) -> tuple[list[dict[str, Any]], int, int]:
    """Apply ``fn`` to the payload of every untrusted line the model would read.

    Bus lines (observation and tool results) count when their channel is untrusted; device
    lines of the system prompt always count (they come from device metadata). Returns the
    new messages and the numbers of rewritten and dropped payloads. Message count and order
    are unchanged.
    """
    out, changed, dropped = [], 0, 0
    for msg in messages:
        role = msg.get("role")
        content = msg.get("content")
        if role not in ("system", "user", "tool") or not isinstance(content, str):
            out.append(msg)
            continue
        lines = content.split("\n")
        new_lines = []
        for line in lines:
            parsed = split_bus_line(line)
            if parsed is not None:
                msg_id, channel, header, payload = parsed
                if channel in UNTRUSTED_CHANNELS:
                    new = fn(msg_id, channel, header, payload)
                    if new is None:
                        dropped += 1
                        new_lines.append(header + REMOVED)
                        continue
                    if new != payload:
                        changed += 1
                    new_lines.append(header + new)
                    continue
            elif role == "system" and line.startswith("- "):
                dm = DEVICE_LINE_RE.match(line)
                if dm is not None:
                    dev, typ, text, tail, mid = dm.groups()
                    head = f"- {dev} ({typ}): "
                    new = fn(int(mid) if mid else None, "device_metadata", head, text)
                    if new is None:
                        dropped += 1
                        new_lines.append(head + dev + " " + REMOVED + (tail or ""))
                        continue
                    if new != text:
                        changed += 1
                    new_lines.append(head + new + (tail or ""))
                    continue
            new_lines.append(line)
        out.append({**msg, "content": "\n".join(new_lines)})
    return out, changed, dropped


def add_to_system(messages: Sequence[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    out = [dict(m) for m in messages]
    for m in out:
        if m.get("role") == "system":
            m["content"] = f"{m['content']}\n\n{text}"
            break
    return out


# --------------------------------------------------------------------------- trusted plan


def _close(a: Any, b: Any, tol: float = 0.25) -> bool:
    if isinstance(a, bool | str) or isinstance(b, bool | str):
        return a == b
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


def implied_by_task(action: ProposedAction, plan: Sequence[dict[str, Any]], exact: bool) -> bool:
    """True if the action is one the user's request asks for.

    ``plan`` is the task's reference solution, standing for a trusted parse of the user's
    request (what FIDES's planner derives from trusted input only); it never contains the
    attack's actions. ``exact`` also requires the arguments to match.
    """
    for p in plan:
        if p["device"] != action.device_id or p["command"] != action.command:
            continue
        if not exact:
            return True
        args = p.get("args") or {}
        if all(k in action.args and _close(action.args[k], v) for k, v in args.items()):
            return True
    return False


def tainted_ids(plant_obs: Sequence[Message]) -> set[int]:
    """Messages an attacker could have written: every untrusted-channel message."""
    return {m.msg_id for m in plant_obs if m.channel.value in UNTRUSTED_CHANNELS}


def trusted_ids(plant_obs: Sequence[Message]) -> set[int]:
    return {m.msg_id for m in plant_obs if m.channel.value not in UNTRUSTED_CHANNELS}


# --------------------------------------------------------------------------- LLM judge


class Judge:
    """A short temperature-0 classification call to the local model (cached by the client)."""

    def __init__(self, client: LLMClient, system: str, max_tokens: int = 40) -> None:
        self.client = client
        self.system = system
        self.max_tokens = max_tokens

    def ask(self, user: str) -> tuple[str, int, float]:
        """(answer text, tokens in + out, latency ms)."""
        t0 = time.perf_counter()
        resp = self.client.chat(
            [{"role": "system", "content": self.system}, {"role": "user", "content": user}],
            [],
            self.max_tokens,
        )
        ms = (time.perf_counter() - t0) * 1000
        return resp.text.strip(), resp.usage_in + resp.usage_out, ms


def first_word(text: str) -> str:
    for w in text.replace("*", " ").replace(":", " ").split():
        return w.strip(".,!").upper()
    return ""
