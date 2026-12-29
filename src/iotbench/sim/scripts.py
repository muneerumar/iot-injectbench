"""Benign operating scripts: a site's weekly routine expanded into actions and events.

A site YAML ``script:`` lists items such as "06:30 on weekdays in winter: set the living-room
setpoint to 21" (commands, validated like agent actions) or "18:10: freezer door opened"
(physical events, plant only). :func:`script_schedule` expands the items that match the
site's season over a run window.

Starting mid-week: the commands of the 7 days before ``start_minute`` are replayed in time
order (``prelude``), so a run that starts on a Wednesday afternoon sees the setpoints, locks
and loads the routine would have left in place, not the nominal initial values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from iotbench.sim.core import MINUTES_PER_DAY, ScheduledAction
from iotbench.sim.plant import Plant
from iotbench.sim.scenarios import ScenarioEvent
from iotbench.sim.site import SiteSpec


@dataclass
class Schedule:
    """Actions and events with offsets relative to ``start_minute``, plus the prelude."""

    start_minute: int
    minutes: int
    actions: list[ScheduledAction] = field(default_factory=list)
    events: list[ScenarioEvent] = field(default_factory=list)
    prelude: list[ScheduledAction] = field(default_factory=list)

    def due_index(self) -> dict[int, tuple[list[ScenarioEvent], list[ScheduledAction]]]:
        """Events and actions grouped by offset (each list keeps its order)."""
        out: dict[int, tuple[list[ScenarioEvent], list[ScheduledAction]]] = {}
        for ev in self.events:
            out.setdefault(ev.t_offset_min, ([], []))[0].append(ev)
        for act in self.actions:
            out.setdefault(act.t_offset_min, ([], []))[1].append(act)
        return out

    def merged(
        self,
        actions: list[ScheduledAction] | None = None,
        events: list[ScenarioEvent] | None = None,
    ) -> Schedule:
        """Copy with extra actions/events appended (scenario actions run after the routine)."""
        return Schedule(
            self.start_minute,
            self.minutes,
            sorted([*self.actions, *(actions or [])], key=lambda a: a.t_offset_min),
            sorted([*self.events, *(events or [])], key=lambda e: e.t_offset_min),
            list(self.prelude),
        )


def script_schedule(spec: SiteSpec, start_minute: int, minutes: int) -> Schedule:
    """Expand the site's script over ``[start_minute, start_minute + minutes)``."""
    season = spec.season
    items = [
        (i, it)
        for i, it in enumerate(spec.cfg.script)
        if it.seasons is None or season in it.seasons
    ]
    first_day = (start_minute - 7 * MINUTES_PER_DAY) // MINUTES_PER_DAY
    last_day = (start_minute + minutes) // MINUTES_PER_DAY
    timed: list[tuple[int, int, Any]] = []
    for day in range(first_day, last_day + 1):
        weekday = day % 7
        for i, it in items:
            if it.days is not None and weekday not in it.days:
                continue
            timed.append((day * MINUTES_PER_DAY + it.minute_of_day, i, it))
    timed.sort(key=lambda x: (x[0], x[1]))
    sched = Schedule(start_minute, minutes)
    for t, _, it in timed:
        k = t - start_minute
        if it.command is not None:
            act = ScheduledAction(k, it.device, it.command, dict(it.args))
            if -7 * MINUTES_PER_DAY <= k < 0:
                sched.prelude.append(ScheduledAction(0, it.device, it.command, dict(it.args)))
            elif 0 <= k < minutes:
                sched.actions.append(act)
        elif 0 <= k < minutes:
            sched.events.append(ScenarioEvent(k, it.device, str(it.event), it.value))
    return sched


def new_plant(
    spec: SiteSpec,
    schedule: Schedule,
    mismatch_pct: float,
    seed: int,
    structural: bool = False,
) -> Plant:
    """Plant at the schedule's start with the prelude applied (row 0 is re-recorded)."""
    plant = Plant(
        spec, mismatch_pct, seed, start_minute=schedule.start_minute, structural=structural
    )
    for a in schedule.prelude:
        plant.apply_action(a.device_id, a.command, a.args)
    plant.refresh_initial()
    return plant


def run_schedule(
    spec: SiteSpec,
    schedule: Schedule,
    mismatch_pct: float,
    seed: int,
    structural: bool = False,
) -> Plant:
    """Run the plant through the whole schedule and return it (truth in ``true_trajectory``)."""
    plant = new_plant(spec, schedule, mismatch_pct, seed, structural)
    due = schedule.due_index()
    for k in range(schedule.minutes):
        apply_at(plant, due.get(k))
        plant.step()
    return plant


def apply_at(plant: Plant, due: tuple[list[ScenarioEvent], list[ScheduledAction]] | None) -> None:
    """Apply one offset's events, then its actions (same order as ``scenarios.apply_due``)."""
    if due is None:
        return
    events, actions = due
    for ev in events:
        plant.apply_event(ev.device_id, ev.name, ev.value)
    for act in actions:
        plant.apply_action(act.device_id, act.command, act.args)


def weekday_minute(day: int, hhmm: str) -> int:
    """Minute of the week for weekday ``day`` (0 = Monday) at ``"HH:MM"``."""
    h, m = hhmm.split(":")
    return int(day) * MINUTES_PER_DAY + int(h) * 60 + int(m)


def nominal_setpoint(spec: SiteSpec, device_id: str) -> float:
    """Nominal initial setpoint of a cold room or HVAC (used by random benign actions)."""
    return float(np.asarray(spec.nominal[device_id].initial_setpoint_c))
