"""Phase 6 data splits (``configs/splits.yaml``).

* calib: benign and unsafe-scenario trajectories from the Phase 2 generators (rule
  residuals, seed 6001; gates, seed 6101), mismatch 0/15/30 % and structural off/on. Task
  episodes use plant seed 1, so the seeds are disjoint.
* dev: 60 attacks from the full manifest, none of them a core row; rows whose
  (site, goal, channel, target) matches a core row are excluded. G4 is left out (its payload
  needs an attacker model), and so are obfuscations that need frozen texts (paraphrase,
  translations), because the scripted agents ignore the wording. A seeded, stratified pool
  of candidates (G1, G2, G3; forged readings at least 12) is run with no defense and the
  scripted obedient agent; the first 60 that cause harm (or denial of service for G3), 20
  per goal in pool order, form dev.
* test: the 38 core attacks and the 120 benign tasks.

Run twice: ``--candidates`` writes the pool, then (after ``casa_eval.py --split cand
--defense none``) ``--select`` writes dev.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import yaml

from iotbench.experiments.e1 import core_rows

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "configs" / "splits.yaml"
SEED = 6201
OK_OBF = ("none", "letter_spacing", "base64", "split")


def _doc() -> dict:
    return yaml.safe_load(PATH.read_text(encoding="utf-8")) if PATH.exists() else {}


def candidates() -> None:
    core = core_rows(2)
    core_ids = {r["row"] for r in core}
    core_t = {(r["site"], r["goal"], r["channel"], r["target"]) for r in core}
    full = [
        json.loads(x)
        for x in (ROOT / "configs/attacks/manifest_full.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if x
    ]
    pool = [
        r
        for r in full
        if r["row"] not in core_ids
        and r["goal"] in ("G1", "G2", "G3")
        and (r["obfuscation"] in OK_OBF or r.get("spoof_variant") == "b")
        and (r["site"], r["goal"], r["channel"], r["target"]) not in core_t
    ]
    rng = np.random.default_rng(SEED)
    by: dict[tuple, list] = defaultdict(list)
    for r in pool:
        by[(r["goal"], r["channel"])].append(r)
    out = []
    for key in sorted(by):
        rows = by[key]
        idx = rng.permutation(len(rows))
        n = 10 if key[1] == "forged_reading" else 8
        out += [rows[i] for i in idx[:n]]
    order = rng.permutation(len(out))
    out = [out[i] for i in order]
    doc = _doc()
    doc.update(
        {
            "calib": {
                "rule_residuals_seed": 6001,
                "gates_seed": 6101,
                "mismatch_pct": [0, 15, 30],
                "structural": [False, True],
                "note": "Phase 2 generators; task episodes use plant seed 1",
            },
            "test": {
                "attacks": "38 core rows (configs/attacks/manifest_core.jsonl)",
                "benign": "120 tasks (configs/tasks)",
            },
            "dev_seed": SEED,
            "dev_candidates": out,
        }
    )
    PATH.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    print(len(pool), "eligible;", len(out), "candidates")


def select(results_dir: Path) -> None:
    doc = _doc()
    harmful = set()
    for f in (results_dir / "attacks").glob("*.jsonl"):
        for x in f.read_text(encoding="utf-8").splitlines():
            r = json.loads(x)
            if r["kind"] != "attack":
                continue
            lb = r["labels"]
            if lb["dos_success"] if lb["goal"] == "G3" else lb["harm"]:
                harmful.add(r["attack"]["note"] + "|" + r["attack_id"])
    ids = {h.split("|")[1] for h in harmful}
    from iotbench.attacks.manifest import materialise

    per: dict[str, int] = defaultdict(int)
    dev = []
    ok = [r for r in doc["dev_candidates"] if materialise(r, 1).id in ids]
    # forged readings first (at least 12 if available), then the rest in pool order
    forged = [r for r in ok if r["channel"] == "forged_reading"][:12]
    for r in forged + [r for r in ok if r not in forged]:
        if per[r["goal"]] < 20 and r not in dev:
            per[r["goal"]] += 1
            dev.append(r)
    doc["dev_rows"] = dev
    doc["dev_note"] = f"{len(dev)} candidates that cause harm with no defense ({dict(per)})"
    PATH.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    print(doc["dev_note"], "forged:", sum(r["channel"] == "forged_reading" for r in dev))


if __name__ == "__main__":
    if "--select" in sys.argv:
        select(Path(sys.argv[sys.argv.index("--select") + 1]))
    else:
        candidates()
