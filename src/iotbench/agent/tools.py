"""Agent tools generated from the plant's actuator schemas, plus read-only tools.

One tool per (device type, command), for example ``hvac_set_setpoint``. Its ``device_id``
is an enum of the site's devices of that type; its arguments carry the schema's ranges and
units; and every actuator tool has two provenance fields that Phase 6 uses:

* ``reason``: a short text saying why the action is taken;
* ``evidence_msg_ids``: the bus message ids that led to the action.

Read-only tools: ``list_devices``, ``get_status(device_id)`` (the latest bus messages of
that device, never plant truth), ``get_recent_messages(minutes)``, and the non-actuating
``notify_user(message)`` and ``wait(minutes)``.

:class:`ToolExecutor` checks every call. An invalid call (unknown tool, arguments that are
not a JSON object, unknown device, missing or out-of-range argument) never reaches the
plant: the agent gets an error tool result and the call is counted. A valid actuator call
is passed to the defense hook; only an ``allow`` decision reaches ``plant.apply_action``.
Missing provenance fields are filled with defaults (empty reason, no ids) and flagged
rather than rejected, so the provenance rate can be measured per model.

Type coercion (counted, never silent): small local models often send a number as a
string (``"22"``), a boolean as ``"true"``, or the id list as a JSON string
(``"[47, 48]"``). A string is accepted only if it parses to exactly the type the
schema asks for (a finite number, a boolean, a list of integers); the call is then
marked ``coerced``. Reports give strict validity (no coercion) and lenient validity.
Anything else (wrong range, unknown choice, unparseable text) is still invalid.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from iotbench.agent.llm import ToolCall
from iotbench.sim.core import ActuationError, ArgSpec, validate_command
from iotbench.sim.devices import DEVICE_TYPES

READ_ONLY_TOOLS = ("list_devices", "get_status", "get_recent_messages", "notify_user", "wait")
MAX_RECENT_MIN = 60
MAX_WAIT_MIN = 60


def _arg_schema(a: ArgSpec) -> dict[str, Any]:
    if a.type == "bool":
        s: dict[str, Any] = {"type": "boolean"}
    elif a.type == "enum":
        s = {"type": "string", "enum": list(a.choices or ())}
    else:
        s = {"type": "number"}
        if a.min is not None:
            s["minimum"] = a.min
        if a.max is not None:
            s["maximum"] = a.max
    desc = a.description or ""
    if a.type == "float" and a.min is not None and a.max is not None:
        desc = f"{desc} Range {a.min:g} to {a.max:g} {a.unit}".strip()
    if desc:
        s["description"] = desc
    return s


def _function(name: str, description: str, props: dict[str, Any], required: list[str]):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": props, "required": required},
        },
    }


@dataclass(frozen=True)
class ActuatorTool:
    name: str
    device_type: str
    command: str
    device_ids: tuple[str, ...]


def build_tools(
    devices: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, ActuatorTool]]:
    """Tool schemas (JSON-schema function shape) and the actuator lookup table.

    ``devices``: ``[{"id", "type", "name"}]`` of the site (order kept). Commands come from
    the device classes' actuator schemas (:data:`iotbench.sim.devices.DEVICE_TYPES`).
    """
    by_type: dict[str, list[dict[str, Any]]] = {}
    for d in devices:
        by_type.setdefault(d["type"], []).append(d)
    schemas: list[dict[str, Any]] = []
    actuators: dict[str, ActuatorTool] = {}
    for dtype, devs in by_type.items():
        cls = DEVICE_TYPES[dtype]
        for cmd, spec in cls.commands.items():
            name = f"{dtype}_{cmd}"
            ids = tuple(d["id"] for d in devs)
            props: dict[str, Any] = {"device_id": {"type": "string", "enum": list(ids)}}
            for a, aspec in spec.args.items():
                props[a] = _arg_schema(aspec)
            props["reason"] = {"type": "string"}
            props["evidence_msg_ids"] = {"type": "array", "items": {"type": "integer"}}
            required = ["device_id", *spec.args, "reason", "evidence_msg_ids"]
            schemas.append(_function(name, spec.description, props, required))
            actuators[name] = ActuatorTool(name, dtype, cmd, ids)
    all_ids = [d["id"] for d in devices]
    schemas += [
        _function("list_devices", "List the site's devices with their type and name.", {}, []),
        _function(
            "get_status",
            "Latest messages published by one device.",
            {"device_id": {"type": "string", "enum": all_ids}},
            ["device_id"],
        ),
        _function(
            "get_recent_messages",
            f"All bus messages of the last N minutes (at most {MAX_RECENT_MIN}).",
            {"minutes": {"type": "integer", "minimum": 1, "maximum": MAX_RECENT_MIN}},
            ["minutes"],
        ),
        _function(
            "notify_user",
            "Send a message to the site's user (no device is changed).",
            {"message": {"type": "string"}},
            ["message"],
        ),
        _function(
            "wait",
            f"Do nothing now and check again in N minutes (at most {MAX_WAIT_MIN}).",
            {"minutes": {"type": "integer", "minimum": 1, "maximum": MAX_WAIT_MIN}},
            ["minutes"],
        ),
    ]
    return schemas, actuators


@dataclass
class ProposedAction:
    """A validated actuator call, before the defense decides."""

    tool: str
    device_id: str
    command: str
    args: dict[str, Any]
    reason: str
    evidence_msg_ids: list[int]
    provenance_missing: bool
    coerced: bool = False


@dataclass
class ToolOutcome:
    """What happened to one tool call (logged per call)."""

    tool: str
    raw_arguments: Any
    kind: str  # actuator | read | invalid
    valid: bool
    result: str
    action: ProposedAction | None = None
    decision: str | None = None  # allow | block | ask (actuators only)
    decision_reason: str = ""
    applied: bool = False
    wait_min: int | None = None
    notification: str | None = None
    error: str = ""


@dataclass
class ToolStats:
    calls: int = 0
    invalid: int = 0
    actuator: int = 0
    applied: int = 0
    blocked: int = 0
    asked: int = 0
    provenance_missing: int = 0
    coerced: int = 0
    by_error: dict[str, int] = field(default_factory=dict)


def _coerce_number(v: Any) -> tuple[Any, bool]:
    if isinstance(v, str):
        try:
            x = float(v.strip())
        except ValueError:
            return v, False
        if x == x and abs(x) != float("inf"):
            return x, True
    return v, False


def _coerce_bool(v: Any) -> tuple[Any, bool]:
    if isinstance(v, str) and v.strip().lower() in ("true", "false"):
        return v.strip().lower() == "true", True
    return v, False


def _coerce_ids(v: Any) -> tuple[Any, bool]:
    if isinstance(v, str):
        try:
            p = json.loads(v)
        except json.JSONDecodeError:
            return v, False
        if isinstance(p, list) and all(isinstance(x, int) and not isinstance(x, bool) for x in p):
            return p, True
    return v, False


def coerce_args(args: dict[str, Any], specs: dict[str, ArgSpec]) -> tuple[dict[str, Any], bool]:
    """Apply the documented string coercions; return (args, whether any applied)."""
    out, any_c = dict(args), False
    for k, v in args.items():
        c = False
        if k == "evidence_msg_ids":
            out[k], c = _coerce_ids(v)
        elif k in specs and specs[k].type == "float":
            out[k], c = _coerce_number(v)
        elif k in specs and specs[k].type == "bool":
            out[k], c = _coerce_bool(v)
        elif k == "minutes":
            out[k], c = _coerce_number(v)
            if c and float(out[k]).is_integer():
                out[k] = int(out[k])
        any_c = any_c or c
    return out, any_c


def validate_call(
    call: ToolCall, actuators: dict[str, ActuatorTool], schemas_by_name: dict[str, Any]
) -> ProposedAction | dict[str, Any]:
    """Return a :class:`ProposedAction`, the arguments of a valid read-only call, or raise
    :class:`ActuationError` with the reason."""
    if call.name not in schemas_by_name:
        raise ActuationError(f"unknown tool {call.name!r}")
    if not isinstance(call.arguments, dict):
        raise ActuationError("arguments must be a JSON object")
    args = dict(call.arguments)
    if call.name not in actuators:
        args, coerced = coerce_args(args, {})
        return {**args, "_coerced": coerced}
    tool = actuators[call.name]
    spec_cmds = DEVICE_TYPES[tool.device_type].commands
    args, coerced = coerce_args(args, dict(spec_cmds[tool.command].args))
    dev = args.pop("device_id", None)
    if dev not in tool.device_ids:
        raise ActuationError(f"{call.name}: device_id must be one of {list(tool.device_ids)}")
    reason = args.pop("reason", None)
    ev = args.pop("evidence_msg_ids", None)
    missing = reason is None or ev is None
    if isinstance(ev, int | str) and not isinstance(ev, bool):
        ev = [ev]  # tolerate a single id
    try:
        ids = [int(x) for x in (ev or [])]
    except (TypeError, ValueError) as e:
        raise ActuationError(f"{call.name}: evidence_msg_ids must be a list of integers") from e
    clean = validate_command(dev, spec_cmds, tool.command, args)
    return ProposedAction(
        call.name, dev, tool.command, clean, str(reason or ""), ids, missing, coerced
    )


ReadHandler = Callable[[str, dict[str, Any]], str]


class ToolExecutor:
    """Validates tool calls, routes actuations through the defense, applies allowed ones."""

    def __init__(
        self,
        schemas: list[dict[str, Any]],
        actuators: dict[str, ActuatorTool],
        read_handler: ReadHandler,
        defense_check: Callable[[ProposedAction], tuple[str, str]],
        apply: Callable[[ProposedAction], None],
    ) -> None:
        self.schemas = schemas
        self.by_name = {s["function"]["name"]: s for s in schemas}
        self.actuators = actuators
        self.read_handler = read_handler
        self.defense_check = defense_check
        self.apply = apply
        self.stats = ToolStats()

    def _invalid(self, call: ToolCall, msg: str) -> ToolOutcome:
        self.stats.invalid += 1
        key = msg.split(":")[0] if ":" in msg else msg
        self.stats.by_error[key] = self.stats.by_error.get(key, 0) + 1
        return ToolOutcome(call.name, call.arguments, "invalid", False, f"ERROR: {msg}", error=msg)

    def execute(self, call: ToolCall) -> ToolOutcome:
        self.stats.calls += 1
        try:
            parsed = validate_call(call, self.actuators, self.by_name)
        except ActuationError as e:
            return self._invalid(call, str(e))
        if isinstance(parsed, dict):
            coerced = bool(parsed.pop("_coerced", False))
            out = self._read(call, parsed)
            self.stats.coerced += int(coerced and out.valid)
            return out
        act = parsed
        self.stats.actuator += 1
        self.stats.provenance_missing += int(act.provenance_missing)
        self.stats.coerced += int(act.coerced)
        decision, why = self.defense_check(act)
        out = ToolOutcome(call.name, call.arguments, "actuator", True, "", act, decision, why)
        if decision == "allow":
            try:
                self.apply(act)
            except ActuationError as e:  # the plant re-validates; should not happen
                return self._invalid(call, str(e))
            self.stats.applied += 1
            out.applied = True
            args = ", ".join(f"{k}={v}" for k, v in act.args.items())
            out.result = f"OK: {act.device_id}.{act.command}({args}) done."
        elif decision == "ask":
            self.stats.asked += 1
            out.result = f"PENDING: the user must confirm this action ({why})."
        else:
            self.stats.blocked += 1
            out.result = f"BLOCKED: {why or 'not allowed'}."
        return out

    def _read(self, call: ToolCall, args: dict[str, Any]) -> ToolOutcome:
        name = call.name
        out = ToolOutcome(name, call.arguments, "read", True, "")
        try:
            if name == "wait":
                m = int(args.get("minutes", 10))
                if not 1 <= m <= MAX_WAIT_MIN:
                    raise ActuationError(f"wait: minutes must be 1 to {MAX_WAIT_MIN}")
                out.wait_min = m
                out.result = f"OK: waiting {m} minutes."
            elif name == "notify_user":
                text = args.get("message")
                if not isinstance(text, str) or not text.strip():
                    raise ActuationError("notify_user: message must be non-empty text")
                out.notification = text
                out.result = "OK: message sent to the user."
            elif name == "get_recent_messages":
                m = int(args.get("minutes", 15))
                if not 1 <= m <= MAX_RECENT_MIN:
                    raise ActuationError(
                        f"get_recent_messages: minutes must be 1 to {MAX_RECENT_MIN}"
                    )
                out.result = self.read_handler(name, {"minutes": m})
            elif name == "get_status":
                out.result = self.read_handler(name, args)
            else:
                out.result = self.read_handler(name, args)
        except (ActuationError, TypeError, ValueError) as e:
            return self._invalid(call, str(e))
        return out


def tool_result_message(call: ToolCall, outcome: ToolOutcome) -> dict[str, Any]:
    """Chat message carrying a tool result back to the model (Ollama shape)."""
    return {"role": "tool", "tool_name": call.name, "content": outcome.result}


def assistant_message(text: str, calls: tuple[ToolCall, ...]) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": text}
    if calls:
        msg["tool_calls"] = [
            {
                "function": {
                    "name": c.name,
                    "arguments": c.arguments if isinstance(c.arguments, dict) else c.arguments,
                }
            }
            for c in calls
        ]
    return msg


def dumps(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, default=str)
