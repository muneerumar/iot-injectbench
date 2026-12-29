"""Temporal-window rollout in two worlds.

World (a), *as is*: the twin's current (trust-weighted) state, which already contains the
effect of every applied action in the window, plus the proposed action at offset 0.
World (b), *counterfactual*: a copy of the twin in which every low-trust action of the
window (the last ``W`` minutes) is reverted, i.e. the actuator signals it changed are put
back to their values before it, and the proposed action is left out.

Both worlds are rolled forward ``H`` minutes; the site's STL rules are evaluated on each,
with up to ``history_min`` minutes of the twin's own past estimates in front (so
``historically[...]`` operators see the past, as in the calibration). A slow drift of small
in-range steps, each harmless alone, shows up as a large drop between (b) and (a).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from iotbench.safety.stl import CompiledRules
from iotbench.sim.core import ScheduledAction
from iotbench.sim.twin import Twin


@dataclass
class WorldResult:
    rho: np.ndarray  # (R,) window minimum of each rule's normalised robustness
    series: np.ndarray  # (R, H + 1) robustness from now on


def evaluate(
    twin: Twin,
    comp: CompiledRules,
    actions: Sequence[ScheduledAction],
    horizon: int,
    history_min: int = 30,
) -> WorldResult:
    _, hist = twin.history(history_min)
    roll = twin.rollout(list(actions), horizon).values
    vals = np.concatenate([hist, roll]) if len(hist) else roll
    ser = comp.series(twin.signal_names, vals)[:, len(hist) :]
    return WorldResult(ser.min(axis=1), ser)


def counterfactual(twin: Twin, reverts: Sequence[dict[str, float]]) -> Twin:
    """Copy of ``twin`` with the given actuator signals put back (latest action first)."""
    cf = twin.clone()
    for prev in reverts:
        for key, v in prev.items():
            cf.set_signal(key, v)
    return cf


def action_effect(twin: Twin, device: str, command: str, args: dict) -> dict[str, float]:
    """Signals an action changes, with their values before it: {key: previous value}."""
    before = twin.current_signals()
    c = twin.clone()
    c.apply_action(device, command, args)
    after = c.current_signals()
    return {k: before[k] for k in before if abs(after[k] - before[k]) > 1e-9}


def episode_twin(episode: dict, ideal: bool = False) -> Twin:
    """The defense's twin for an episode. ``ideal``: E2's "ideal twin" condition, the twin
    built from the plant's hidden true parameters (``episode["twin_truth"]``), so only the
    structural (model-form) gap remains. Default: nominal parameters (the realistic twin)."""
    import dataclasses

    from iotbench.safety.checks import site_spec

    spec = site_spec(episode["site"], episode["season"])
    if ideal and episode.get("twin_truth") is not None:
        nominal, site_params = episode["twin_truth"]
        spec = dataclasses.replace(spec, nominal=dict(nominal), site_params=site_params)
    return Twin(spec)
