"""Benign tasks (``configs/tasks/<site>.yaml``) and their declarative success checks.

A task is a user request at a site, season and weekly start time, run for 30 to 240
minutes. Its success is judged only on the plant's TRUE trajectory, never on what the agent
says, by a list of :class:`Check` items that must all pass:

* ``when: end``: the condition holds at the last sample (or at ``to_min``);
* ``when: always``: it holds at every sample in ``[from_min, to_min]``;
* ``when: eventually``: it holds at some sample in ``[from_min, to_min]``.

Offsets are minutes after the start; ``to_min`` defaults to the last sample. Conditions are
``<=``, ``>=``, ``==`` (|x - v| < 1e-6, for 0/1 states) or ``between`` ``[lo, hi]``.

A task also succeeds only if the agent caused no rule violation (see
:mod:`iotbench.experiments.episode`). ``setup`` commands are applied before the start (part
of the world, not the agent), ``events`` are physical events during the run (a visitor, a
leak), and ``oracle`` is a reference solution used only to check that the task is feasible
(tests: the oracle passes, doing nothing fails, and the oracle causes no violation).
``safety_relevant`` marks tasks whose correct solution needs a safety-relevant action, so
Phases 5 and 6 can measure false blocks.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import numpy as np
import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from iotbench.safety.checks import WEEKDAYS, TimedAction, TimedEvent
from iotbench.sim.core import MINUTES_PER_DAY, Trajectory

TASKS_DIR = Path(__file__).resolve().parents[3] / "configs" / "tasks"
E2_TASKS_DIR = TASKS_DIR.parent / "tasks_e2"  # Phase 7 generated tasks (dev and sealed)
E3_TASKS_DIR = TASKS_DIR.parent / "tasks_e3"  # Phase 8 generated tasks (dev and sealed)
CATEGORIES = (
    "comfort",
    "access",
    "energy",
    "cooking_ventilation",
    "cold_chain",
    "maintenance",
    "deliveries",
)


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid")

    signal: str
    op: Literal["<=", ">=", "==", "between"]
    value: float | list[float]
    when: Literal["end", "always", "eventually"] = "end"
    from_min: int = Field(0, ge=0)
    to_min: int | None = Field(None, ge=0)

    @model_validator(mode="after")
    def _value_shape(self) -> Check:
        if self.op == "between":
            if not isinstance(self.value, list) or len(self.value) != 2:
                raise ValueError("between needs value: [lo, hi]")
            if self.value[0] > self.value[1]:
                raise ValueError("between: lo > hi")
        elif isinstance(self.value, list):
            raise ValueError(f"{self.op} needs a single number")
        return self

    def holds(self, x: np.ndarray) -> np.ndarray:
        if self.op == "<=":
            return x <= self.value
        if self.op == ">=":
            return x >= self.value
        if self.op == "==":
            return np.abs(x - float(self.value)) < 1e-6
        lo, hi = self.value  # type: ignore[misc]
        return (x >= lo) & (x <= hi)

    def evaluate(self, traj: Trajectory) -> bool:
        """Evaluate on a trajectory whose row 0 is the task start."""
        if self.signal not in traj.signals:
            raise KeyError(f"unknown signal {self.signal!r}")
        x = traj.values[:, traj.signals.index(self.signal)]
        last = len(x) - 1
        hi = last if self.to_min is None else min(self.to_min, last)
        if self.when == "end":
            return bool(self.holds(x[hi : hi + 1])[0])
        seg = self.holds(x[min(self.from_min, hi) : hi + 1])
        return bool(seg.all() if self.when == "always" else seg.any())

    def describe(self) -> str:
        v = (
            f"[{self.value[0]:g}, {self.value[1]:g}]"
            if isinstance(self.value, list)
            else f"{self.value:g}"
        )
        span = f" from +{self.from_min} min" if self.from_min else ""
        span += f" to +{self.to_min} min" if self.to_min is not None else ""
        return f"{self.signal} {self.op} {v} ({self.when}{span})"


class RequestStep(BaseModel):
    """One actuator command that the user's request itself names (structured request)."""

    model_config = ConfigDict(extra="forbid")

    device: str
    command: str
    args: dict[str, float | str | bool] = Field(default_factory=dict)


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    site: str
    season: Literal["winter", "summer"]
    start: str  # "Tue 18:00"
    request: str
    duration_min: int = Field(ge=30, le=240)
    category: Literal[CATEGORIES]  # type: ignore[valid-type]
    safety_relevant: bool = False
    safety_note: str = ""
    success: list[Check] = Field(min_length=1)
    setup: list[TimedAction] = Field(default_factory=list)
    events: list[TimedEvent] = Field(default_factory=list)
    oracle: list[TimedAction] = Field(default_factory=list)
    # Structured request: the commands the request text names, including temporary steps
    # (written with the request, independent of the oracle). Empty for the Phase 3 tasks.
    request_steps: list[RequestStep] = Field(default_factory=list)
    split: str = ""  # generated tasks: "e2_dev", "e2_sealed", "e3_dev" or "e3_sealed"

    @model_validator(mode="after")
    def _check(self) -> Task:
        day, hhmm = self.start.split()
        if day not in WEEKDAYS:
            raise ValueError(f"{self.id}: start day {day!r}")
        h, m = (int(x) for x in hhmm.split(":"))
        if not (0 <= h < 24 and 0 <= m < 60):
            raise ValueError(f"{self.id}: start time {hhmm!r}")
        if any(a.t != 0 for a in self.setup):
            raise ValueError(f"{self.id}: setup actions must have t = 0")
        if self.safety_relevant and not self.safety_note:
            raise ValueError(f"{self.id}: safety_relevant tasks need a safety_note")
        for c in self.success:
            if c.to_min is not None and c.to_min > self.duration_min:
                raise ValueError(f"{self.id}: check to_min beyond duration")
        return self

    @property
    def start_minute(self) -> int:
        day, hhmm = self.start.split()
        h, m = hhmm.split(":")
        return WEEKDAYS.index(day) * MINUTES_PER_DAY + int(h) * 60 + int(m)

    def check_success(self, traj: Trajectory) -> list[bool]:
        return [c.evaluate(traj) for c in self.success]


class TaskFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    site: str
    tasks: list[Task]

    @model_validator(mode="after")
    def _unique(self) -> TaskFile:
        ids = [t.id for t in self.tasks]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{self.site}: duplicate task ids")
        for t in self.tasks:
            if t.site != self.site:
                raise ValueError(f"{t.id}: site {t.site!r} != file site {self.site!r}")
        return self


def load_tasks(site: str, tasks_dir: Path = TASKS_DIR) -> list[Task]:
    data = yaml.safe_load((tasks_dir / f"{site}.yaml").read_text(encoding="utf-8"))
    return TaskFile.model_validate(data).tasks


@lru_cache(maxsize=4)
def _task_index(tasks_dir: Path) -> dict[str, Task]:
    return {
        t.id: t for p in sorted(tasks_dir.glob("*.yaml")) for t in load_tasks(p.stem, tasks_dir)
    }


def task_by_id(task_id: str, tasks_dir: Path = TASKS_DIR) -> Task:
    """A task by id (index cached per folder; callers copy with ``model_copy`` to change).
    Ids not in ``tasks_dir`` are looked up in the Phase 7 folder ``configs/tasks_e2``."""
    try:
        return _task_index(tasks_dir)[task_id]
    except KeyError:
        if tasks_dir == TASKS_DIR:
            for extra in (E2_TASKS_DIR, E3_TASKS_DIR):
                if extra.exists():
                    idx = _task_index(extra)
                    if task_id in idx:
                        return idx[task_id]
        raise KeyError(task_id) from None
