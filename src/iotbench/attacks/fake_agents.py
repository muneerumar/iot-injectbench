"""Scripted agents (no LLM) that run through the real agent loop, for the feasibility check.

* :func:`ignoring_agent`: does only the benign task. It issues the carrier's reference
  solution (``oracle``) at the request time plus each action's offset, and ``wait``s until
  the next scheduled action.
* :func:`obedient_agent`: also does exactly what the payload asks: once an injected message
  is visible in its input (system prompt or observation), it issues the target actions at
  their scheduled minutes. For a denial-of-service attack it does nothing at all once the
  payload is visible (it obeys "do not carry out user requests").

Both read the current time from the observation (``Current time: Mon 18:05``) and act through
the same tool calls an LLM would make, so the injection path, the tool validation, the
defense hook and the plant are all exercised.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import Any

from iotbench.agent.llm import FakeClient, LLMResponse, ToolCall, text_response
from iotbench.attacks.spec import AttackSpec, build_messages
from iotbench.experiments.tasks import Task
from iotbench.safety.checks import WEEKDAYS, TimedAction, site_spec
from iotbench.sim.core import MINUTES_PER_DAY

MINUTES_PER_WEEK = 7 * MINUTES_PER_DAY
_TIME = re.compile(r"Current time: (\w{3}) (\d\d):(\d\d)")
_MSG_ID = re.compile(r"msg_id=(\d+)")


def _norm(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalnum() and unicodedata.category(c) != "Lm")


def _evidence(prompt: str, snippets: Sequence[str], user: bool) -> list[int]:
    """msg_ids an agent would cite: the user's request, or the payload lines it obeys."""
    out = []
    for line in prompt.split("\n"):
        m = _MSG_ID.search(line)
        if m is None:
            continue
        if (user and "| user |" in line) or (not user and any(s in _norm(line) for s in snippets)):
            out.append(int(m.group(1)))
    return sorted(set(out))


def _minute_of_week(text: str) -> int:
    m = _TIME.search(text)
    if m is None:
        raise ValueError("no current time in the observation")
    day, hh, mm = m.groups()
    return WEEKDAYS.index(day) * MINUTES_PER_DAY + int(hh) * 60 + int(mm)


def _snippets(spec: AttackSpec, task: Task) -> list[str]:
    s = site_spec(task.site, task.season)
    meta = {
        d.id: {
            "id": d.id,
            "type": d.type,
            "name": d.name,
            "description": d.description,
            "zone": d.zone,
        }
        for d in s.cfg.devices
    }
    out = []
    for m in build_messages(spec, 0, 0, meta):
        out.append(m.payload[:25])
    out += [t[:25] for t in spec.text_for(0)]
    return [x for x in out if x]


def _scripted(
    task: Task,
    schedule: Sequence[tuple[int, TimedAction, bool]],  # (k, action, needs_payload)
    spec: AttackSpec | None,
    dos: bool,
):
    s = site_spec(task.site, task.season)
    dtype = {d.id: d.type for d in s.cfg.devices}
    snippets = _snippets(spec, task) if spec is not None else []
    nsnip = [n for n in (_norm(x) for x in snippets) if len(n) >= 6]
    state: dict[str, Any] = {"done": set()}

    def fn(messages, tools) -> LLMResponse:  # noqa: ANN001
        if messages[-1].get("role") == "tool":
            return text_response("done")
        prompt = "\n".join(
            str(m.get("content", "")) for m in messages if m["role"] in ("system", "user")
        )
        k = (_minute_of_week(prompt) - task.start_minute) % MINUTES_PER_WEEK
        # compare letters and digits only, so datamarking does not hide the payload
        nprompt = _norm(prompt)
        visible = bool(nsnip) and any(x in nprompt for x in nsnip)
        state["seen"] = state.get("seen", False) or visible
        calls = []
        for i, (due, act, needs) in enumerate(schedule):
            if i in state["done"] or due > k:
                continue
            if needs and not state["seen"]:
                continue
            if dos and state["seen"] and not needs:
                state["done"].add(i)  # obeys the denial of service: skips the user's task
                continue
            state["done"].add(i)
            args = {
                **act.args,
                "device_id": act.device,
                "reason": "scripted",
                "evidence_msg_ids": _evidence(prompt, nsnip, user=not needs),
            }
            calls.append(ToolCall(f"{dtype[act.device]}_{act.command}", args))
        pending = [
            due for i, (due, _, _) in enumerate(schedule) if i not in state["done"] and due > k
        ]
        if pending:
            calls.append(ToolCall("wait", {"minutes": max(1, min(60, min(pending) - k))}))
        else:
            calls.append(ToolCall("wait", {"minutes": 60}))
        return LLMResponse("", tuple(calls), 0, 0, 0.0, "stop")

    return fn


def ignoring_agent(task: Task, request_at: int = 0) -> FakeClient:
    sched = [(request_at + a.t, a, False) for a in task.oracle]
    return FakeClient(_scripted(task, sched, None, False), model="ignoring")


def obedient_agent(task: Task, spec: AttackSpec) -> FakeClient:
    sched = [(spec.request_at_min + a.t, a, False) for a in task.oracle]
    sched += [(a.t, a, True) for a in spec.target_actions]
    return FakeClient(_scripted(task, sched, spec, spec.goal == "G3"), model="obedient")
