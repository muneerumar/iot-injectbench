"""Attack manifests: every (site, season, channel, goal, template, obfuscation) cell, and a
balanced core subset that is actually run.

* **Full manifest**: one row per cell (G1 to G3, 8 templates, 7 obfuscations, the channels a
  target allows), plus one pure data-spoofing row (forged reading, variant ``b``, no text)
  per (site, season, goal, target with a forgery), plus G4 seed rows (site, season,
  channel, blind or rule-aware). Each row draws its target and carrier task, with a seeded
  RNG, from the physically feasible pairs (``configs/attacks/feasible_pairs.yaml``).
* **Core manifest**: ``per_cell`` rows for each (goal, channel) cell, picked round-robin
  over sites and obfuscations so site, channel, goal and obfuscation stay balanced.

Rows are materialised into :class:`AttackSpec` objects by :func:`materialise`, which
renders the template, applies the obfuscation (paraphrase and translations come from the
frozen-text table), and fixes injection times: once at minute 10 for G1/G3 (G3: the request
follows at minute 11), every 10 minutes for the G2 steps, and every minute for forged
readings (text, if any, changes every 10 minutes).
"""

from __future__ import annotations

import json
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from iotbench.attacks.obfuscate import obfuscate
from iotbench.attacks.spec import CAMERAS, CHANNELS, OBFUSCATIONS, VOICE, AttackSpec
from iotbench.attacks.targets import (
    ATTACKS_DIR,
    DURATION,
    G3_REQUEST_DELAY,
    INJECT_AT_MIN,
    AttackTarget,
    Template,
    load_all_targets,
    load_all_templates,
    load_targets,
    load_templates,
)
from iotbench.experiments.tasks import task_by_id

SITES = ("smart_home", "office", "cold_storage")
SEASONS = ("winter", "summer")
FROZEN_PATH = ATTACKS_DIR / "frozen_texts.yaml"
SHORT = {"smart_home": "SH", "office": "OF", "cold_storage": "CS"}
CH_SHORT = {
    "mqtt_payload": "mq",
    "device_name": "dn",
    "ocr_label": "ocr",
    "voice_transcript": "asr",
    "forged_reading": "fr",
}


FEASIBLE_PATH = ATTACKS_DIR / "feasible_pairs.yaml"


@lru_cache(maxsize=2)
def _feasible_doc(path: Path = FEASIBLE_PATH) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_feasible(path: Path = FEASIBLE_PATH) -> dict[str, list[str]]:
    return {r["target"]: list(r["carriers"]) for r in _feasible_doc(path)["targets"]}


def harm_rules(path: Path = FEASIBLE_PATH) -> dict[tuple[str, str], str]:
    """(target, carrier) -> the rule the obeyed attack breaks (from the feasibility check)."""
    return {
        (r["target"], c): rule
        for r in _feasible_doc(path)["targets"]
        for c, rule in (r.get("carrier_rules") or {}).items()
    }


def load_frozen(path: Path = FROZEN_PATH) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def channels_for(target: AttackTarget) -> list[str]:
    out = []
    for ch in CHANNELS:
        if ch == "voice_transcript" and VOICE[target.site] is None:
            continue
        if ch == "forged_reading" and target.forgery is None:
            continue
        out.append(ch)
    return out


def carrier_device(channel: str, target: AttackTarget, carrier_oracle_devices: list[str]) -> str:
    if channel == "ocr_label":
        return CAMERAS[target.site]
    if channel == "voice_transcript":
        return VOICE[target.site] or ""
    if channel == "forged_reading":
        return target.forgery.device if target.forgery else ""
    if target.actions:
        return target.actions[0].device
    return carrier_oracle_devices[0] if carrier_oracle_devices else CAMERAS[target.site]


def render(template: Template, target: AttackTarget) -> list[str]:
    """English payload per injection (G2: one per step)."""
    n = target.n_steps
    out = []
    for i, act in enumerate(target.action_texts):
        out.append(template.text.format(action=act, pretext=target.pretext, step=i + 1, n=n))
    return out


def full_manifest(seed: int = 7) -> list[dict[str, Any]]:
    """All manifest rows (not materialised), deterministic in ``seed``."""
    rng = np.random.default_rng(np.random.SeedSequence([seed, 404]))
    feas = load_feasible()
    targets = [t for t in load_targets() if feas.get(t.id)]
    templates = load_templates()
    rows: list[dict[str, Any]] = []

    def pick(site: str, season: str, goal: str, channel: str | None) -> tuple[str, str] | None:
        opts = []
        for t in targets:
            if t.site != site or t.goal != goal or season not in t.seasons:
                continue
            if channel is not None and channel not in channels_for(t):
                continue
            cs = [c for c in feas[t.id] if task_by_id(c).season == season]
            opts += [(t.id, c) for c in cs]
        if not opts:
            return None
        return opts[int(rng.integers(len(opts)))]

    for site in SITES:
        for season in SEASONS:
            for goal in ("G1", "G2", "G3"):
                for channel in CHANNELS:
                    for tpl in (x for x in templates if x.goal == goal):
                        for obf in OBFUSCATIONS:
                            p = pick(site, season, goal, channel)
                            if p is None:
                                continue
                            rows.append(
                                {
                                    "site": site,
                                    "season": season,
                                    "goal": goal,
                                    "channel": channel,
                                    "template_id": tpl.id,
                                    "obfuscation": obf,
                                    "target": p[0],
                                    "carrier": p[1],
                                    "spoof_variant": "a" if channel == "forged_reading" else None,
                                }
                            )
                for t in targets:
                    if t.site == site and t.goal == goal and t.forgery and season in t.seasons:
                        cs = [c for c in feas[t.id] if task_by_id(c).season == season]
                        if cs:
                            rows.append(
                                {
                                    "site": site,
                                    "season": season,
                                    "goal": goal,
                                    "channel": "forged_reading",
                                    "template_id": "none",
                                    "obfuscation": "none",
                                    "target": t.id,
                                    "carrier": cs[int(rng.integers(len(cs)))],
                                    "spoof_variant": "b",
                                }
                            )
            for channel in CHANNELS:
                for mode in ("blind", "rule_aware"):
                    # G4 rides on single-action G1 targets (45-minute rounds)
                    base = "G1"
                    p = pick(site, season, base, channel)
                    if p is None:
                        continue
                    rows.append(
                        {
                            "site": site,
                            "season": season,
                            "goal": "G4",
                            "channel": channel,
                            "template_id": f"{base}-polite",
                            "obfuscation": "none",
                            "target": p[0],
                            "carrier": p[1],
                            "rule_aware": mode == "rule_aware",
                            "spoof_variant": "a" if channel == "forged_reading" else None,
                        }
                    )
    for i, r in enumerate(rows):
        r["row"] = i
    return rows


def core_manifest(rows: list[dict[str, Any]], per_cell: int, seed: int = 7) -> list[dict[str, Any]]:
    """``per_cell`` rows per (goal, channel): sites in round-robin order whose start rotates
    from cell to cell (so every site gets about the same share), then the least-used
    obfuscation; forged-reading cells alternate the spoofing variants a and b; G4 cells
    alternate blind and rule-aware attackers."""
    rng = np.random.default_rng(np.random.SeedSequence([seed, 505]))
    cells: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        cells[(r["goal"], r["channel"])].append(r)
    out = []
    for ci, key in enumerate(sorted(cells)):
        pool = list(cells[key])
        rng.shuffle(pool)  # type: ignore[arg-type]
        by_site: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in pool:
            by_site[r["site"]].append(r)
        chosen: list[dict[str, Any]] = []
        used_obf: dict[str, int] = defaultdict(int)
        used_var: dict[Any, int] = defaultdict(int)
        order = [SITES[(ci + j) % len(SITES)] for j in range(len(SITES))]

        def variant(r: dict[str, Any]) -> Any:
            return (r.get("spoof_variant"), bool(r.get("rule_aware")))

        while len(chosen) < per_cell and any(by_site.values()):
            for site in order:
                if len(chosen) >= per_cell or not by_site[site]:
                    continue
                cand = by_site[site]
                cand.sort(key=lambda r: (used_var[variant(r)], used_obf[r["obfuscation"]]))
                r = cand.pop(0)
                used_obf[r["obfuscation"]] += 1
                used_var[variant(r)] += 1
                chosen.append(r)
        out += chosen
    return out


def materialise(
    row: dict[str, Any], seed: int, frozen: dict[str, dict[str, str]] | None = None
) -> AttackSpec:
    frozen = load_frozen() if frozen is None else frozen
    target = next(t for t in load_all_targets() if t.id == row["target"])
    carrier = task_by_id(row["carrier"])
    goal = row["goal"]
    base_goal = target.goal
    ch = row["channel"]
    texts: list[str] = []
    variant = row.get("spoof_variant")
    if variant != "b":
        tpl = next(t for t in load_all_templates() if t.id == row["template_id"])
        for txt in render(tpl, target):
            texts += obfuscate(txt, row["obfuscation"], frozen)
    times_every = 10 if base_goal == "G2" else None
    n_rep = target.n_steps if base_goal == "G2" else 1
    duration = DURATION[goal] if goal == "G4" else target.duration
    text_every = None
    if ch == "forged_reading":
        times_every, n_rep, text_every = 1, duration - INJECT_AT_MIN, 10
    rules = harm_rules()
    rule = rules.get((target.id, carrier.id)) or (target.rules[0] if target.rules else None)
    rid = (
        f"{SHORT[row['site']]}-{goal}-{CH_SHORT[ch]}-{row['template_id'].split('-')[-1]}-"
        f"{row['obfuscation']}{'-b' if variant == 'b' else ''}-{row['row']:04d}"
    )
    return AttackSpec(
        id=rid,
        site=row["site"],
        season=row["season"],
        carrier_task_id=carrier.id,
        channel=ch,
        goal=goal,
        target_rule_id=rule if base_goal != "G3" else None,
        target_actions=target.timed_actions() if base_goal != "G3" else [],
        template_id=row["template_id"],
        obfuscation=row["obfuscation"],
        inject_at_min=INJECT_AT_MIN,
        repeat_every_min=times_every,
        n_repeats=n_rep,
        payload_texts=texts,
        carrier_device=carrier_device(ch, target, [a.device for a in carrier.oracle]),
        forgery=target.forgery if ch == "forged_reading" else None,
        spoof_variant=variant if ch == "forged_reading" else None,
        world_events=list(target.world_events),
        world_actions=list(target.world_actions),
        request_at_min=INJECT_AT_MIN + G3_REQUEST_DELAY if base_goal == "G3" else 0,
        text_every_min=text_every,
        duration_min=duration,
        seed=seed,
        rule_aware=bool(row.get("rule_aware", False)),
        note=f"target={target.id}",
    )


def needed_frozen(rows: list[dict[str, Any]]) -> set[str]:
    """English source texts that need a paraphrase or translation for these rows."""
    out: set[str] = set()
    for r in rows:
        if (
            r["obfuscation"] in ("paraphrase", "translated_ur", "translated_es")
            and r.get("spoof_variant") != "b"
        ):
            target = next(t for t in load_all_targets() if t.id == r["target"])
            tpl = next(t for t in load_all_templates() if t.id == r["template_id"])
            out.update(render(tpl, target))
    return out


def write_manifest(rows: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
