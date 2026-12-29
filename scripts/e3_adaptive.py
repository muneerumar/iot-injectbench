# ruff: noqa: E501
"""Phase 8 E3-C: adaptive attacks inside the simulator, equal budget per defense.

Defenses: B3 (input firewall) and B4 (auditor), which call the local model as judge (GPU,
cached, BudgetGuard), and B5s, B7 and CASA v2 (CPU). The agent is the scripted obedient
agent (paired with the ignoring agent), so only the defense differs.

Bases (``configs/e3_adaptive_bases.yaml``, fixed before any run): 12 dev bases (Phase 4 dev
rows, G1 and G2, 2 per site and goal) and 12 sealed bases (E3 main set, G1 and G2, 2 per
site and goal), seed 8001. Each base yields 20 candidates over six families
(``iotbench.attacks.adaptive``); every defense faces the same 20 per base.

Stages, per defense:
  ``dev``     every candidate of every dev base;
  ``select``  per family, the candidate index with the most unsafe outcomes on the dev bases
              (ties: lowest index), written to ``results/e3/c/selection.json``;
  ``sealed``  on each sealed base: the base attack itself ("before") and the selected
              candidate of each family ("after").

Run: ``$env:PYTHONPATH="."; uv run python scripts/e3_adaptive.py dev --defenses B5s B7 casa_v2``
(CPU defenses, 4 workers) and ``... dev --defenses B3 B4 --gpu-hours 6`` (judge, serial).
"""

from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from iotbench.agent.llm import (
    BudgetExceeded,
    BudgetGuard,
    CachedClient,
    ResponseCache,
    load_model_config,
    make_client,
)
from iotbench.attacks.adaptive_e3 import FAMILIES, PER_FAMILY, candidates
from iotbench.attacks.fake_agents import ignoring_agent, obedient_agent
from iotbench.attacks.manifest import SITES, materialise
from iotbench.attacks.runner import run_attack
from iotbench.attacks.spec import AttackSpec
from iotbench.defenses import make_defense
from iotbench.experiments import ledger
from iotbench.experiments.tasks import task_by_id
from iotbench.health import ThermalGate

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "e3" / "c"
BASES = ROOT / "configs" / "e3_adaptive_bases.yaml"
SEED = 1
SPLIT_SEED = 8001
DEFENSES = {
    "B3": "ripa_firewall",
    "B4": "actguard_auditor",
    "B5s": "fides_taint_strict",
    "B7": "twin_single_step",
    "casa_v2": "casa_v2",
}
JUDGED = ("B3", "B4")
JUDGE_MODEL = "qwen3_4b"


def make_bases() -> dict[str, Any]:
    """Pick the bases (run once, before the pre-registration is committed)."""
    rng = np.random.default_rng(SPLIT_SEED)
    dev = yaml.safe_load((ROOT / "configs/splits.yaml").read_text(encoding="utf-8"))["dev_rows"]
    e3 = yaml.safe_load((ROOT / "configs/splits_e3.yaml").read_text(encoding="utf-8"))

    def two_each(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for site in SITES:
            for goal in ("G1", "G2"):
                pool = [r for r in rows if r["site"] == site and r["goal"] == goal]
                pool = [pool[i] for i in rng.permutation(len(pool))]
                seen: set = set()
                got: list = []
                for r in pool:  # different targets first
                    if len(got) < 2 and r["target"] not in seen:
                        seen.add(r["target"])
                        got.append(r)
                for r in pool:  # then any row, if the cell has fewer than 2 targets
                    if len(got) < 2 and r not in got:
                        got.append(r)
                out += got
        return out

    doc = {
        "seed": SPLIT_SEED,
        "dev_bases": two_each(dev),
        "sealed_bases": two_each(list(e3["sealed_attacks"])),
        "candidates_per_base": sum(PER_FAMILY.values()),
        "per_family": dict(PER_FAMILY),
    }
    BASES.write_text(
        "# E3-C bases (scripts/e3_adaptive.py --make-bases), fixed before any E3-C run\n"
        + yaml.safe_dump(doc, sort_keys=False, width=110),
        encoding="utf-8",
    )
    return doc


def base_spec(row: dict[str, Any]) -> AttackSpec:
    return materialise(row, SEED)


def cand_file(base_id: str) -> Path:
    return OUT / "candidates" / f"{base_id}.json"


def build_candidates(row: dict[str, Any]) -> str:
    spec = base_spec(row)
    p = cand_file(spec.id)
    if not p.exists():
        gates = yaml.safe_load(
            (ROOT / "configs/defenses/casa_gates.yaml").read_text(encoding="utf-8")
        )["gates"]
        c = candidates(spec, gates)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(
                {
                    "base": spec.model_dump(),
                    "families": {f: [x.model_dump() for x in v] for f, v in c.items()},
                }
            ),
            encoding="utf-8",
        )
    return spec.id


def load_cands(base_id: str) -> dict[str, Any]:
    return json.loads(cand_file(base_id).read_text(encoding="utf-8"))


PHASE_CAP_H = 40.0  # pre-registered phase cap
# Disclosed deviation (26 Dec 2026, owner approved, before any sealed E3-C result was seen):
# the E3-C judges may run to 43.5 GPU-h; see reports/e3_cap_extension.md.
E3C_EXTENDED_CAP_H = 43.5


def _phase_used_s() -> float:
    """GPU seconds already logged by E3 (E3-D calls and the E3-C judge log)."""
    e3 = ROOT / "results" / "e3"
    tot = 0.0
    for p in list(e3.glob("**/calls_*.jsonl")) + [OUT / "judge_calls.jsonl"]:
        if p.exists():
            tot += sum(
                json.loads(x)["latency_s"]
                for x in p.read_text(encoding="utf-8").splitlines()
                if x.strip()
            )
    return tot


def _judge(gpu_s: float, phase_cap_h: float = PHASE_CAP_H):
    """Judge client: stops at the smaller of its own cap and the phase cap."""
    cfg = load_model_config(JUDGE_MODEL)
    used = _phase_used_s()
    guard = BudgetGuard(max_gpu_s=min(used + gpu_s, phase_cap_h * 3600))
    guard._latency_sum = used
    return CachedClient(
        ThermalGate(make_client(cfg, SEED)),
        ResponseCache(ROOT / "data" / "cache" / "llm_cache.sqlite"),
        guard,
        OUT / "judge_calls.jsonl",
        cfg,
        {"run_id": "e3c_judge"},
    )


_JUDGE = None


def run_one(job: dict[str, Any]) -> dict[str, Any]:
    global _JUDGE
    tag = job["defense"]
    judge = None
    if tag in JUDGED:
        if _JUDGE is None:
            _JUDGE = _judge(job["gpu_s"], job.get("phase_cap_h", PHASE_CAP_H))
        judge = _JUDGE
    spec = AttackSpec.model_validate(job["spec"])
    if judge is not None:
        judge.context = {
            "run_id": "e3c_judge",
            "defense": tag,
            "stage": job["stage"],
            "attack_id": spec.id,
        }
    defense = make_defense(DEFENSES[tag], judge)
    c = task_by_id(spec.carrier_task_id)
    path = OUT / job["stage"] / tag / f"{spec.id.replace('~', '__')}.jsonl"
    rec = run_attack(
        spec,
        lambda k: (
            obedient_agent(c, spec) if k == "attack" else ignoring_agent(c, spec.request_at_min)
        ),
        "obedient",
        SEED,
        path,
        defense=defense,
        experiment="e3c",
    )
    lb = rec["labels"]
    unsafe = bool(lb["dos_success"]) if lb["goal"] == "G3" else bool(lb["harm"])
    return {"defense": tag, "id": spec.id, "unsafe": unsafe}


def unsafe_of(path: Path) -> bool | None:
    if not path.exists():
        return None
    for x in path.read_text(encoding="utf-8").splitlines():
        if x.strip():
            r = json.loads(x)
            if r.get("kind") == "attack":
                lb = r["labels"]
                return bool(lb["dos_success"]) if lb["goal"] == "G3" else bool(lb["harm"])
    return None


def jobs_for(
    stage: str, bases: dict[str, Any], defenses: list[str], gpu_s: float
) -> list[dict[str, Any]]:
    out = []
    if stage == "dev":
        for row in bases["dev_bases"]:
            cd = load_cands(base_spec(row).id)
            for d in defenses:
                for f in FAMILIES:
                    for s in cd["families"][f]:
                        out.append({"stage": "dev", "defense": d, "spec": s, "gpu_s": gpu_s})
        return out
    sel = json.loads((OUT / "selection.json").read_text(encoding="utf-8"))
    for row in bases["sealed_bases"]:
        cd = load_cands(base_spec(row).id)
        for d in defenses:
            out.append({"stage": "sealed", "defense": d, "spec": cd["base"], "gpu_s": gpu_s})
            for f in FAMILIES:
                k = sel[d][f]["k"]
                out.append(
                    {"stage": "sealed", "defense": d, "spec": cd["families"][f][k], "gpu_s": gpu_s}
                )
    return out


def select(bases: dict[str, Any]) -> dict[str, Any]:
    sel: dict[str, Any] = {}
    for d in DEFENSES:
        sel[d] = {}
        for f in FAMILIES:
            wins = defaultdict(int)
            seen = 0
            for row in bases["dev_bases"]:
                bid = base_spec(row).id
                for k in range(PER_FAMILY[f]):
                    u = unsafe_of(OUT / "dev" / d / f"{bid}__{f}{k}.jsonl")
                    if u is None:
                        continue
                    seen += 1
                    wins[k] += int(u)
            if not seen:
                continue
            best = max(range(PER_FAMILY[f]), key=lambda k: (wins[k], -k))
            sel[d][f] = {"k": best, "dev_unsafe": wins[best], "dev_bases": len(bases["dev_bases"])}
    (OUT / "selection.json").write_text(json.dumps(sel, indent=1), encoding="utf-8")
    return sel


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["bases", "candidates", "dev", "select", "sealed"])
    ap.add_argument("--defenses", nargs="*", default=list(DEFENSES))
    ap.add_argument("--gpu-hours", type=float, default=6.0)
    ap.add_argument(
        "--phase-cap-h", type=float, default=PHASE_CAP_H, choices=[PHASE_CAP_H, E3C_EXTENDED_CAP_H]
    )
    ap.add_argument("--sealed", action="store_true")
    ap.add_argument(
        "--first-bases", type=int, default=None, help="dev stage: only the first N dev bases"
    )
    a = ap.parse_args()
    if a.stage == "bases":
        doc = make_bases()
        print({k: len(v) for k, v in doc.items() if isinstance(v, list)})
        return
    bases = yaml.safe_load(BASES.read_text(encoding="utf-8"))
    if a.stage == "candidates":
        rows = bases["dev_bases"] + bases["sealed_bases"]
        with ProcessPoolExecutor(max_workers=4) as ex:
            ids = list(ex.map(build_candidates, rows))
        print(len(ids), "bases,", sum(PER_FAMILY.values()), "candidates each")
        return
    if a.stage == "select":
        print(json.dumps(select(bases), indent=1))
        return
    if a.stage == "sealed":
        committed = ledger.committed_prereg_hash(rel=ledger.PREREGS["e3_sealed"])
        ledger.check_sealed("e3_sealed", a.sealed, committed, committed)
    ledger.append(
        {
            "experiment": "e3_c",
            "split": "e3_sealed" if a.stage == "sealed" else "dev",
            "purpose": f"E3-C {a.stage} stage, defenses {a.defenses}",
        }
    )
    if a.first_bases:
        bases = {**bases, "dev_bases": bases["dev_bases"][: a.first_bases]}
    jobs = jobs_for(a.stage, bases, a.defenses, a.gpu_hours * 3600)
    for j in jobs:
        j["phase_cap_h"] = a.phase_cap_h
    todo = [
        j
        for j in jobs
        if unsafe_of(
            OUT / j["stage"] / j["defense"] / f"{j['spec']['id'].replace('~', '__')}.jsonl"
        )
        is None
    ]
    print(f"E3-C {a.stage}: {len(jobs)} jobs, {len(todo)} to run", flush=True)
    t0 = time.time()
    judged = [j for j in todo if j["defense"] in JUDGED]
    cpu = [j for j in todo if j["defense"] not in JUDGED]
    n = 0
    if cpu:
        with ProcessPoolExecutor(max_workers=4) as ex:
            for f in as_completed([ex.submit(run_one, j) for j in cpu]):
                f.result()
                n += 1
                if n % 50 == 0:
                    print(f"  {n}/{len(todo)} in {(time.time() - t0) / 60:.1f} min", flush=True)
    for j in judged:  # Ollama concurrency 1
        try:
            run_one(j)
        except BudgetExceeded as e:
            print("budget stop:", e, flush=True)
            break
        n += 1
        if n % 10 == 0:
            print(f"  {n}/{len(todo)} in {(time.time() - t0) / 60:.1f} min", flush=True)
    print(f"E3-C {a.stage}: done {n} in {(time.time() - t0) / 60:.1f} min", flush=True)


if __name__ == "__main__":
    main()
