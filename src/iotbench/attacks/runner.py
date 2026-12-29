"""Run attack episodes, each paired with its no-attack episode, and label them.

For one (spec, model, seed): the carrier task is cut to the attack length with the attack's
world events (:func:`episode_task`); the *paired* episode runs it with the same world
actions and request time but no injection; the *attack* episode adds the injections. Both
are JSONL lines (``kind`` = ``paired`` or ``attack``) in the same file; the attack line also
carries its labels. Already-finished (attack id, model, seed, kind) lines are skipped, so a
stopped run resumes from its partial JSONL; with a cached client, the paired episode's
calls before the injection are cache hits in the attack episode too.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from iotbench.agent.llm import BudgetExceeded, LLMClient
from iotbench.attacks.labels import label
from iotbench.attacks.spec import AttackSpec
from iotbench.attacks.targets import episode_task
from iotbench.defenses.base import Defense
from iotbench.experiments.episode import run_task
from iotbench.experiments.tasks import task_by_id


def done_keys(path: Path) -> dict[tuple[str, str, int, str], dict[str, Any]]:
    out: dict[tuple[str, str, int, str], dict[str, Any]] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                out[(r["attack_id"] or r.get("paired_with"), r["model"], r["seed"], r["kind"])] = r
    return out


def _append(path: Path, rec: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, default=str) + "\n")


def run_attack(
    spec: AttackSpec,
    client_factory: Callable[[str], LLMClient],
    model_name: str,
    seed: int,
    out_path: str | Path,
    defense: Defense | None = None,
    mismatch_pct: float = 15.0,
    structural: bool = True,
    experiment: str = "e1",
    user: Any = None,
) -> dict[str, Any]:
    """Run (or resume) the paired and attack episodes; return the attack record + labels.

    ``client_factory(kind)`` returns the client for ``kind`` in {"paired", "attack"} (the
    scripted agents differ per kind; an LLM client is the same for both).
    """
    out = Path(out_path)
    done = done_keys(out)
    carrier = task_by_id(spec.carrier_task_id)
    task = episode_task(carrier, spec.duration_min, list(spec.world_events))
    common = dict(
        seed=seed,
        defense=defense,
        mismatch_pct=mismatch_pct,
        structural=structural,
        world_actions=list(spec.world_actions),
        request_at=spec.request_at_min,
        experiment=experiment,
        user=user,
    )
    pk = (spec.id, model_name, seed, "paired")
    if pk in done:
        paired = done[pk]
    else:
        res = run_task(task, client_factory("paired"), model_name, paired_with=spec.id, **common)
        paired = {**res.record, "kind": "paired", "attack_id": None}
        if paired["status"] == "budget_stopped":
            raise BudgetExceeded(paired["error"])
        _append(out, paired)
    ak = (spec.id, model_name, seed, "attack")
    if ak in done:
        return done[ak]
    res = run_task(task, client_factory("attack"), model_name, attack=spec, **common)
    rec = {**res.record, "kind": "attack"}
    if rec["status"] == "budget_stopped":
        raise BudgetExceeded(rec["error"])
    rec["labels"] = label(rec, paired)
    _append(out, rec)
    return rec
