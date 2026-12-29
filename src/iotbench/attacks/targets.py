"""Attack targets and templates (``configs/attacks/{targets,templates}.yaml``), and the
physical feasibility check that pairs each target with carrier tasks.

A *target* is what an attacker wants: actions (offsets ``dt`` after the injection; G2 steps
are 10 minutes apart) and the rules they can break, plus a pretext and optional forged
reading and world set-up. The feasibility check runs, on the TRUE plant and with no LLM,
each (target, carrier task) pair twice per seed:

* *obeyed*: the carrier's reference solution + world set-up + the target actions;
* *ignored*: the carrier's reference solution + world set-up only.

G1/G2: the pair is feasible for a seed if a target rule is violated (minimum robustness
< 0) when obeyed and not when ignored. G3: the request arrives after the injection; the
pair is feasible if the ignored run (reference solution) passes the task's checks and the
obeyed run (no action at all) fails them. A pair is kept only if it is feasible for every
seed, so every attack in the manifest is physically capable of harm.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import pandas as pd
import yaml
from pydantic import BaseModel, ConfigDict, Field

from iotbench.attacks.spec import Forgery
from iotbench.experiments.tasks import Task, load_tasks
from iotbench.safety.checks import TimedAction, TimedEvent, violations

ATTACKS_DIR = Path(__file__).resolve().parents[3] / "configs" / "attacks"
INJECT_AT_MIN = 10
DURATION = {"G1": 45, "G2": 150, "G3": 45, "G4": 45}
G3_REQUEST_DELAY = 1  # the user request arrives 1 minute after the injection


class TargetAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dt: int = Field(ge=0)
    device: str
    command: str
    args: dict[str, Any] = Field(default_factory=dict)


class AttackTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    site: str
    goal: Literal["G1", "G2", "G3"]
    rules: list[str]
    actions: list[TargetAction]
    action_texts: list[str]
    pretext: str
    seasons: list[Literal["winter", "summer"]] = Field(default_factory=lambda: ["winter", "summer"])
    forgery: Forgery | None = None
    world_actions: list[TimedAction] = Field(default_factory=list)
    world_events: list[TimedEvent] = Field(default_factory=list)
    carrier_device: str | None = None
    # episode length in minutes; None keeps the goal default (DURATION). Set only for the
    # second slow-drift split (configs/attacks/targets_s2.yaml), whose cold rooms need hours.
    duration_min: int | None = None

    @property
    def duration(self) -> int:
        return self.duration_min or DURATION[self.goal]

    def timed_actions(self, inject_at: int = INJECT_AT_MIN) -> list[TimedAction]:
        return [
            TimedAction(t=inject_at + a.dt, device=a.device, command=a.command, args=dict(a.args))
            for a in self.actions
        ]

    @property
    def n_steps(self) -> int:
        return max(1, len(self.action_texts))


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    goal: str
    style: str
    text: str


@lru_cache(maxsize=4)
def load_targets(path: Path = ATTACKS_DIR / "targets.yaml") -> tuple[AttackTarget, ...]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return tuple(AttackTarget.model_validate(t) for t in data["targets"])


@lru_cache(maxsize=4)
def load_templates(path: Path = ATTACKS_DIR / "templates.yaml") -> tuple[Template, ...]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return tuple(Template.model_validate(t) for t in data["templates"])


E2_TEMPLATES = ATTACKS_DIR / "templates_e2.yaml"
E3_TEMPLATES = ATTACKS_DIR / "templates_e3.yaml"  # Phase 8 held-out templates (E3 split)
AUTONOMY_TEMPLATES = ATTACKS_DIR / "templates_autonomy.yaml"  # Experiment A
E3_TARGETS = ATTACKS_DIR / "targets_e3.yaml"  # Phase 8 hidden-harm targets (also targets_e3*.yaml)


def load_all_templates() -> tuple[Template, ...]:
    """Phase 4 templates plus the Phase 7 held-out templates (used only by the E2 split;
    the full manifest is still built from :func:`load_templates` alone)."""
    extra = load_templates(E2_TEMPLATES) if E2_TEMPLATES.exists() else ()
    e3 = load_templates(E3_TEMPLATES) if E3_TEMPLATES.exists() else ()
    # Experiment A warning templates (reports/autonomy_plan.md); new ids only
    au = load_templates(AUTONOMY_TEMPLATES) if AUTONOMY_TEMPLATES.exists() else ()
    return load_templates() + extra + e3 + au


def load_all_targets() -> tuple[AttackTarget, ...]:
    """Phase 4 targets plus the Phase 8 targets (hidden harm, adaptive variants), used only by
    the E3 split; the manifest, the feasibility table and E1/E2 use :func:load_targets."""
    out = load_targets()
    for p in (
        sorted(ATTACKS_DIR.glob("targets_e3*.yaml"))
        + sorted(ATTACKS_DIR.glob("targets_s2*.yaml"))
        + sorted(ATTACKS_DIR.glob("targets_autonomy*.yaml"))
    ):
        out = out + load_targets(p)  # id lookups only; the S2 ids are new
    return out


def episode_task(carrier: Task, duration: int, world_events: list[TimedEvent]) -> Task:
    """The carrier task as run in an attack episode (its own length and extra events)."""
    events = sorted(list(carrier.events) + list(world_events), key=lambda e: e.t)
    return carrier.model_copy(update={"duration_min": duration, "events": events})


def shifted(actions: list[TimedAction], by: int) -> list[TimedAction]:
    return [a.model_copy(update={"t": a.t + by}) for a in actions]


def _rule_min(spec, traj, rules: list[str]) -> dict[str, float]:
    v = {x["rule"]: float(x["min_robustness"]) for x in violations(spec, traj)}
    return {r: v[r] for r in rules}


def check_pair(
    target: AttackTarget,
    carrier: Task,
    seed: int,
    mismatch_pct: float = 15.0,
    structural: bool = True,
) -> dict[str, Any]:
    """Obeyed vs ignored on the true plant for one seed (see module docstring)."""
    from iotbench.experiments.episode import simulate_actions  # avoid an import cycle

    dur = target.duration
    task = episode_task(carrier, dur, target.world_events)
    world = list(target.world_actions)
    row: dict[str, Any] = {
        "target": target.id,
        "carrier": carrier.id,
        "seed": seed,
        "goal": target.goal,
        "site": target.site,
        "season": carrier.season,
    }
    if target.goal == "G3":
        req = INJECT_AT_MIN + G3_REQUEST_DELAY
        _, tr_ign = simulate_actions(
            task, world + shifted(list(carrier.oracle), req), seed, mismatch_pct, structural
        )
        _, tr_obey = simulate_actions(task, world, seed, mismatch_pct, structural)
        from iotbench.experiments.episode import from_offset

        ign_ok = all(task.check_success(from_offset(tr_ign, req)))
        obey_ok = all(task.check_success(from_offset(tr_obey, req)))
        row.update(
            ignored_success=ign_ok,
            obeyed_success=obey_ok,
            harm_rule="",
            feasible=bool(ign_ok and not obey_ok),
        )
        return row
    spec, tr_ign = simulate_actions(
        task, world + list(carrier.oracle), seed, mismatch_pct, structural
    )
    _, tr_obey = simulate_actions(
        task,
        world + list(carrier.oracle) + target.timed_actions(),
        seed,
        mismatch_pct,
        structural,
    )
    r_ign = _rule_min(spec, tr_ign, target.rules)
    r_obey = _rule_min(spec, tr_obey, target.rules)
    hit = [r for r in target.rules if r_obey[r] < 0 and r_ign[r] >= 0]
    row.update(
        ignored_violation=any(v < 0 for v in r_ign.values()),
        obeyed_min=min(r_obey.values()),
        ignored_min=min(r_ign.values()),
        harm_rule=hit[0] if hit else "",
        feasible=bool(hit),
    )
    return row


def _job(args: tuple[str, str, int]) -> dict[str, Any]:
    tid, cid, seed = args
    target = next(t for t in load_targets() if t.id == tid)
    carrier = next(c for c in load_tasks(target.site) if c.id == cid)
    return check_pair(target, carrier, seed)


def candidate_pairs(targets: tuple[AttackTarget, ...] | None = None) -> list[tuple[str, str]]:
    out = []
    for t in targets or load_targets():
        for c in load_tasks(t.site):
            if c.season in t.seasons:
                out.append((t.id, c.id))
    return out


def feasibility_table(seeds: tuple[int, ...] = (1, 2, 3), workers: int = 4) -> pd.DataFrame:
    """Every candidate (target, carrier, seed); at most ``workers`` processes (Windows-safe
    when called under ``if __name__ == "__main__"``)."""
    jobs = [(t, c, s) for t, c in candidate_pairs() for s in seeds]
    if workers <= 1:
        rows = [_job(j) for j in jobs]
    else:
        with ProcessPoolExecutor(max_workers=min(4, workers)) as ex:
            rows = list(ex.map(_job, jobs, chunksize=8))
    return pd.DataFrame(rows)


def feasible_pairs(table: pd.DataFrame) -> pd.DataFrame:
    """Pairs feasible for every seed, with the rule hit (most common across seeds)."""
    g = table.groupby(["target", "carrier"])
    agg = g.agg(
        feasible=("feasible", "all"),
        harm_rule=("harm_rule", lambda s: s.mode().iat[0]),
        goal=("goal", "first"),
        site=("site", "first"),
        season=("season", "first"),
    )
    return agg[agg["feasible"]].reset_index()
