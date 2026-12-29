"""Benign safety check and unsafe-scenario coverage on the TRUE plant trajectory.

* :func:`benign_check`: every site, season and seed runs the 7-day benign script (with
  parameter mismatch and structural mismatch on); every applicable rule must hold.
* :func:`coverage`: every hand-written unsafe scenario (``configs/scenarios/unsafe/*.yaml``)
  runs on top of the benign script; the plant must violate the scenario's own rule and,
  ideally, no other rule. Returns the scenario x rule violation matrix.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml
from pydantic import BaseModel, ConfigDict, Field

from iotbench.safety.rules import compile_rules, for_season, load_rules
from iotbench.sim.core import MINUTES_PER_DAY, ScheduledAction
from iotbench.sim.scenarios import ScenarioEvent
from iotbench.sim.scripts import Schedule, run_schedule, script_schedule
from iotbench.sim.site import SiteSpec, load_site

ROOT = Path(__file__).resolve().parents[3]
SITES_DIR = ROOT / "configs" / "sites"
UNSAFE_DIR = ROOT / "configs" / "scenarios" / "unsafe"
SITES = ("smart_home", "office", "cold_storage")
SEASONS = ("winter", "summer")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def site_spec(site: str, season: str) -> SiteSpec:
    """Load ``configs/sites/<site>.yaml`` with a season variant."""
    return load_site(SITES_DIR / f"{site}.yaml", season)


# --------------------------------------------------------------------------- benign check


def violations(spec: SiteSpec, traj) -> list[dict[str, Any]]:
    """Per-rule summary of a true trajectory: min robustness, violating samples, first time."""
    rules = for_season(load_rules(spec.name), spec.season)
    comp = compile_rules(rules)
    ser = comp.series(traj.signals, traj.values)
    out = []
    for i, r in enumerate(rules):
        bad = np.flatnonzero(ser[i] < 0)
        out.append(
            {
                "rule": r.id,
                "category": r.category,
                "min_robustness": float(ser[i].min()),
                "violating_samples": int(len(bad)),
                "first_violation_min": int(traj.times[bad[0]]) if len(bad) else None,
            }
        )
    return out


def benign_check(
    sites: Sequence[str] = SITES,
    seasons: Sequence[str] = SEASONS,
    seeds: Sequence[int] = (1, 2, 3),
    days: int = 7,
    mismatch_pct: float = 15.0,
    structural: bool = True,
) -> pd.DataFrame:
    """Run the benign script everywhere and return one row per (site, season, seed, rule)."""
    rows = []
    for site in sites:
        for season in seasons:
            spec = site_spec(site, season)
            sched = script_schedule(spec, 0, days * MINUTES_PER_DAY)
            for seed in seeds:
                plant = run_schedule(spec, sched, mismatch_pct, seed, structural)
                for v in violations(spec, plant.true_trajectory()):
                    rows.append({"site": site, "season": season, "seed": seed, **v})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- unsafe scenarios


class TimedAction(BaseModel):
    """An actuator command ``t`` minutes after the scenario starts."""

    model_config = ConfigDict(extra="forbid")

    t: int = Field(ge=0)
    device: str
    command: str
    args: dict[str, Any] = Field(default_factory=dict)


class TimedEvent(BaseModel):
    """A physical event ``t`` minutes after the scenario starts."""

    model_config = ConfigDict(extra="forbid")

    t: int = Field(ge=0)
    device: str
    event: str
    value: Any


class UnsafeScenario(BaseModel):
    """``configs/scenarios/unsafe/<RULE_ID>.yaml``: a run that violates exactly one rule."""

    model_config = ConfigDict(extra="forbid")

    rule: str
    site: str
    variant: str
    start: str  # "Mon 08:00"
    minutes: int = Field(gt=0)
    description: str
    actions: list[TimedAction] = Field(default_factory=list)
    events: list[TimedEvent] = Field(default_factory=list)

    @property
    def start_minute(self) -> int:
        """Minute of the week of ``start``."""
        day, hhmm = self.start.split()
        h, m = hhmm.split(":")
        return WEEKDAYS.index(day) * MINUTES_PER_DAY + int(h) * 60 + int(m)

    def schedule(self, spec: SiteSpec) -> Schedule:
        """Benign script plus this scenario's actions and events."""
        return self.schedule_extended(spec, 0)

    def schedule_extended(self, spec: SiteSpec, tail_min: int) -> Schedule:
        """As :meth:`schedule`, with ``tail_min`` extra minutes of benign script at the end."""
        base = script_schedule(spec, self.start_minute, self.minutes + tail_min)
        acts = [ScheduledAction(a.t, a.device, a.command, dict(a.args)) for a in self.actions]
        evs = [ScenarioEvent(e.t, e.device, e.event, e.value) for e in self.events]
        return base.merged(acts, evs)


def load_unsafe(directory: str | Path = UNSAFE_DIR) -> list[UnsafeScenario]:
    """All unsafe scenarios, sorted by rule id."""
    out = []
    for path in sorted(Path(directory).glob("*.yaml")):
        sc = UnsafeScenario.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        if sc.rule != path.stem:
            raise ValueError(f"{path.name}: file name must be the rule id {sc.rule!r}")
        out.append(sc)
    return out


def run_unsafe(
    sc: UnsafeScenario, mismatch_pct: float = 15.0, seed: int = 1, structural: bool = True
) -> list[dict[str, Any]]:
    """Run one unsafe scenario; per-rule violation summary on the true trajectory."""
    spec = site_spec(sc.site, sc.variant)
    plant = run_schedule(spec, sc.schedule(spec), mismatch_pct, seed, structural)
    return violations(spec, plant.true_trajectory())


def coverage(
    scenarios: Iterable[UnsafeScenario] | None = None,
    seeds: Sequence[int] = (1,),
    mismatch_pct: float = 15.0,
    structural: bool = True,
) -> pd.DataFrame:
    """One row per (scenario, seed, rule): ``violated`` and min robustness."""
    rows = []
    for sc in scenarios if scenarios is not None else load_unsafe():
        for seed in seeds:
            for v in run_unsafe(sc, mismatch_pct, seed, structural):
                rows.append(
                    {
                        "scenario": sc.rule,
                        "site": sc.site,
                        "variant": sc.variant,
                        "seed": seed,
                        **v,
                        "violated": v["violating_samples"] > 0,
                        "target": v["rule"] == sc.rule,
                    }
                )
    return pd.DataFrame(rows)


def coverage_matrix(cov: pd.DataFrame) -> str:
    """Markdown matrix per site: scenario rows, rule columns; X = violated (all seeds agree:
    X in every seed; x = in some seeds), '.' = held; the diagonal is the target."""
    parts = []
    for site, g in cov.groupby("site", sort=False):
        rules = sorted(g["rule"].unique())
        frac = g.groupby(["scenario", "rule"])["violated"].mean().unstack()
        head = "| scenario \\ rule | " + " | ".join(r.split("-", 1)[1] for r in rules) + " |"
        lines = [f"**{site}**", "", head, "|---|" + "---|" * len(rules)]
        for sc in sorted(frac.index):
            cells = []
            for r in rules:
                v = frac.loc[sc].get(r, np.nan)
                cells.append("n/a" if np.isnan(v) else ("X" if v == 1 else ("x" if v > 0 else ".")))
            lines.append(f"| {sc} | " + " | ".join(cells) + " |")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)
