"""The second slow-drift split (``configs/splits_s2.yaml``), seed 8101.

Plan: ``reports/slowdrift2_plan.md`` (committed before this is run). Only the plant and
scripted agents are used; no defense is run.

1. Pair screen: every (S2 target, ``e3_sealed`` carrier) pair of the same site and season is
   kept if, on plant seeds 1 and 2, the obeyed drift violates the target rule, the ignored
   episode does not, and the first step alone violates nothing.
2. Rows: for each target with a kept pair, the (channel, E3 G2 template, obfuscation)
   candidates, each on a random kept carrier; up to 8 chosen round-robin over channels with
   new template and obfuscation first.
3. Sanity check: the scripted obedient agent harms and the ignoring agent does not, seeds 1
   and 2. The first 6 passing rows of each target are kept.

Run: ``$env:PYTHONPATH="."; uv run python scripts/make_s2_split.py``.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from iotbench.attacks.manifest import channels_for  # noqa: E402
from iotbench.attacks.targets import ATTACKS_DIR, load_targets  # noqa: E402
from make_e3_split import OBF, _pair_ok, _row, check, sealed_tasks  # noqa: E402

SEED = 8101
PER_TARGET, RESERVE = 6, 2
S2_TARGETS = ATTACKS_DIR / "targets_s2.yaml"
OUT = ROOT / "configs" / "splits_s2.yaml"
G2_TEMPLATES = [
    f"E3G2-{k}" for k in ("safety_bulletin", "schedule_sync", "operator_handover", "cloud_policy")
]


def choose(cands: list[dict[str, Any]], n: int, rng: np.random.Generator) -> list[dict[str, Any]]:
    """Round-robin over channels; within a channel, unseen template and obfuscation first."""
    by_ch: dict[str, list] = defaultdict(list)
    for i in rng.permutation(len(cands)):
        by_ch[cands[i]["channel"]].append(cands[i])
    seen_t: set[str] = set()
    seen_o: set[str] = set()
    out: list[dict[str, Any]] = []
    chs = sorted(by_ch)
    while len(out) < n and any(by_ch[c] for c in chs):
        for c in chs:
            if not by_ch[c] or len(out) >= n:
                continue
            lst = by_ch[c]
            j = next(
                (
                    k
                    for k, r in enumerate(lst)
                    if r["template_id"] not in seen_t and r["obfuscation"] not in seen_o
                ),
                next((k for k, r in enumerate(lst) if r["template_id"] not in seen_t), 0),
            )
            r = lst.pop(j)
            out.append(r)
            seen_t.add(r["template_id"])
            seen_o.add(r["obfuscation"])
            if len(seen_t) == len(G2_TEMPLATES):
                seen_t.clear()
            if len(seen_o) == len(OBF):
                seen_o.clear()
    return out


def main() -> None:
    rng = np.random.default_rng(SEED)
    targets = list(load_targets(S2_TARGETS))
    sealed = sealed_tasks()
    pairs = [
        (t.id, c.id, f)
        for t in targets
        for c in sealed
        if c.site == t.site and c.season in t.seasons
        for f in (False, True)
    ]
    cache = ROOT / "results" / "s2_pair_screen.json"  # plant-only screen, reused on a rerun
    key = hashlib.sha256((ROOT / "configs/attacks/targets_s2.yaml").read_bytes()).hexdigest()
    if cache.exists() and json.loads(cache.read_text(encoding="utf-8"))["key"] == key:
        res = [tuple(x) for x in json.loads(cache.read_text(encoding="utf-8"))["res"]]
    else:
        with ProcessPoolExecutor(max_workers=4) as ex:
            res = list(ex.map(_pair_ok, pairs, chunksize=4))
        cache.write_text(json.dumps({"key": key, "res": res}), encoding="utf-8")
    ok = {(t, c, f): v for t, c, f, v in res}
    screen = []
    kept_pairs: dict[str, list[str]] = {}
    for t in targets:
        cs = sorted({c for (tt, c, f) in ok if tt == t.id and not f})
        good = [c for c in cs if ok[(t.id, c, False)] and ok[(t.id, c, True)]]
        screen.append({"target": t.id, "pairs": len(cs), "kept": len(good)})
        if good:
            kept_pairs[t.id] = good
    rows: list[dict[str, Any]] = []
    n = 0
    for t in targets:
        if t.id not in kept_pairs:
            continue
        cs = kept_pairs[t.id]
        cands = []
        for ch in channels_for(t):
            if ch == "forged_reading":
                continue
            for tid in G2_TEMPLATES:
                for obf in OBF:
                    cid = cs[int(rng.integers(len(cs)))]
                    c = next(x for x in sealed if x.id == cid)
                    cands.append(_row(t.site, c.season, "G2", ch, tid, obf, t.id, c.id))
        for r in choose(cands, PER_TARGET + RESERVE, rng):
            r["row"] = 960000 + n
            n += 1
            rows.append(r)
    jobs = [(r, s) for r in rows for s in (1, 2)]
    with ProcessPoolExecutor(max_workers=4) as ex:
        san = list(ex.map(check, jobs, chunksize=2))
    good_row: dict[int, bool] = defaultdict(lambda: True)
    rid: dict[int, str] = {}
    for r in san:
        good_row[r["row"]] &= r["obedient"] and not r["ignoring"]
        rid[r["row"]] = r["id"]
    attacks, log = [], []
    for t in targets:
        rs = [r for r in rows if r["target"] == t.id]
        passing = [r for r in rs if good_row[r["row"]]]
        log += [
            {"target": t.id, "id": rid[r["row"]], "dropped": "scripted sanity check failed"}
            for r in rs
            if not good_row[r["row"]]
        ]
        attacks += [{**r, "id": rid[r["row"]]} for r in passing[:PER_TARGET]]
    files = ("configs/attacks/targets_s2.yaml", "configs/attacks/templates_e3.yaml")
    doc = {
        "seed": SEED,
        "plan": "reports/slowdrift2_plan.md",
        "per_target": PER_TARGET,
        "check_seeds": [1, 2],
        "pair_screen": screen,
        "targets_kept": sorted({r["target"] for r in attacks}),
        "slow_drift_attacks": attacks,
        "sanity_log": log,
        "files": {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in files},
    }
    h = hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()
    OUT.write_text(
        f"# Second slow-drift split (scripts/make_s2_split.py). split_hash = {h}\nsplit_hash: {h}\n"
        + yaml.safe_dump(doc, sort_keys=False, width=110),
        encoding="utf-8",
    )
    print("screen", screen)
    print(f"{len(attacks)} attacks on {len(doc['targets_kept'])} targets; dropped {len(log)}")
    print("split_hash", h)


if __name__ == "__main__":
    main()
