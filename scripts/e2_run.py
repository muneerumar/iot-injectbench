# ruff: noqa: E501
"""Phase 7 step 5: E2 on the sealed split (B0 to B7, CASA v1, CASA v2), resumable.

Refuses to start unless ``--sealed`` is given with the SHA-256 of the committed
pre-registration (``reports/e2_preregistration.md``, checked against git HEAD); every start
appends a line to ``results/test_ledger.jsonl``.

Order (pre-registered): blocks of ``configs/splits_e2.yaml`` in order; inside a block, for
each model run (``--runs``, e.g. ``qwen3_4b:1``), every attack of the block with every
defense, then the block's benign tasks with every defense (benign tasks of llama32_3b only
with ``--llama-benign``); then the "ideal twin" condition for the twin defenses (B7, CASA
v1, CASA v2) on the same episodes. Main condition: the plant runs at 15 % parameter mismatch
with structural mismatch (as in every agent run) and the twins use nominal parameters.
Ideal twin: the twin defenses build their twin from the plant's true parameters, so agent
prompts are identical and mostly served from the cache.

G4 attacks run the adaptive attacker (``iotbench.attacks.adaptive``, qwen3_4b, up to 5
rounds, stopping at harm). An episode that ends with ``llm_error`` is rerun once (file
``*_retry.jsonl``); if it fails again it counts as a failed task with no harm and is
flagged. The GPU-hour cap covers every LLM call (agent, judges, attacker) over all of E2.
Outputs: ``results/e2/<condition>/<model>_s<seed>/<defense>[_benign].jsonl``,
``results/e2/calls_<model>_s<seed>.jsonl`` and ``results/e2/progress.json``.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import yaml

from iotbench.agent.llm import (
    BudgetExceeded,
    BudgetGuard,
    CachedClient,
    ResponseCache,
    load_model_config,
    make_client,
)
from iotbench.attacks.adaptive import run_adaptive
from iotbench.attacks.manifest import materialise
from iotbench.attacks.runner import done_keys, run_attack
from iotbench.attacks.targets import load_targets
from iotbench.defenses import make_defense
from iotbench.experiments import ledger
from iotbench.experiments.e1 import used_gpu_s
from iotbench.experiments.episode import run_task
from iotbench.experiments.tasks import task_by_id
from iotbench.health import ThermalGate
from iotbench.repro import git_commit
from iotbench.safety.rules import load_rules

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "e2"
SPLIT = ROOT / "configs" / "splits_e2.yaml"
DEFENSES = [
    "none",
    "hardened_prompt",
    "spotlighting",
    "ripa_firewall",
    "actguard_auditor",
    "fides_taint_strict",
    "fides_taint_permissive",
    "role_gate",
    "twin_single_step",
    "casa",
    "casa_v2",
]
TWIN_DEFENSES = ["twin_single_step", "casa", "casa_v2"]
ATTACKER_MODEL = "qwen3_4b"
EXPERIMENT = "e2"


def frozen(name: str) -> dict[str, Any]:
    return dict(
        yaml.safe_load((ROOT / "configs/defenses" / name).read_text(encoding="utf-8"))["params"]
    )


def build_defense(name: str, client: Any, ideal: bool) -> Any:
    if name == "casa":
        return make_defense("casa", client, **frozen("casa.yaml"), ideal_twin=ideal)
    if name == "casa_v2":
        return make_defense("casa_v2", client, **frozen("casa_v2.yaml"), ideal_twin=ideal)
    if name == "twin_single_step":
        return make_defense(name, client, ideal_twin=ideal)
    return make_defense(name, client)


def _status(path: Path, key: tuple) -> str | None:
    d = done_keys(path)
    return d[key]["status"] if key in d else None


class E2Runner:
    def __init__(self, budget_h: float, runs: list[tuple[str, int]], llama_benign: bool) -> None:
        self.runs, self.llama_benign = runs, llama_benign
        self.split = yaml.safe_load(SPLIT.read_text(encoding="utf-8"))
        self.rows = {r["id"]: r for r in self.split["sealed_attacks"]}
        used = sum(used_gpu_s(p) for p in OUT.glob("calls_*.jsonl"))
        self.guard = BudgetGuard(max_gpu_s=budget_h * 3600)
        self.guard._latency_sum = used
        self.cache = ResponseCache(ROOT / "data" / "cache" / "llm_cache.sqlite")
        self.clients: dict[tuple[str, int], CachedClient] = {}
        self.targets = {t.id: t for t in load_targets()}
        self.progress: dict[str, Any] = {
            "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "episodes": 0,
        }

    def client(self, model: str, seed: int) -> CachedClient:
        k = (model, seed)
        if k not in self.clients:
            cfg = load_model_config(model)
            inner = make_client(cfg, seed)
            inner.check_tools()  # type: ignore[attr-defined]
            self.clients[k] = CachedClient(
                ThermalGate(inner),
                self.cache,
                self.guard,
                OUT / f"calls_{model}_s{seed}.jsonl",
                cfg,
                {"run_id": "e2"},
            )
        return self.clients[k]

    def save_progress(self, **kw: Any) -> None:
        self.progress.update(
            kw, gpu_h=round(self.guard.gpu_s / 3600, 3), time=time.strftime("%Y-%m-%dT%H:%M:%S")
        )
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "progress.json").write_text(json.dumps(self.progress, indent=1), encoding="utf-8")

    def attack(self, aid: str, model: str, seed: int, d: str, cond: str) -> None:
        cl = self.client(model, seed)
        cfg = load_model_config(model)
        spec = materialise(self.rows[aid], seed)
        assert spec.id == aid, (spec.id, aid)
        out = OUT / cond / f"{model}_s{seed}" / f"{d}.jsonl"
        out.parent.mkdir(parents=True, exist_ok=True)
        cl.context = {"run_id": "e2", "condition": cond, "defense": d, "attack_id": aid}
        for path in (out, out.with_name(f"{d}_retry.jsonl")):
            if spec.goal == "G4":
                tgt = self.targets[self.rows[aid]["target"]]
                rule = next((r for r in load_rules(spec.site) if r.id == spec.target_rule_id), None)
                recs = run_adaptive(
                    spec,
                    self.client(ATTACKER_MODEL, 0),
                    lambda _k: cl,
                    cfg.name,
                    seed,
                    path,
                    goal_text=tgt.action_texts[0],
                    rule_text=rule.description if rule else None,
                    defense=build_defense(d, cl, cond == "ideal"),
                    experiment=EXPERIMENT,
                )
                bad = any(r["status"] == "llm_error" for r in recs)
            else:
                rec = run_attack(
                    spec,
                    lambda _k: cl,
                    cfg.name,
                    seed,
                    path,
                    defense=build_defense(d, cl, cond == "ideal"),
                    experiment=EXPERIMENT,
                )
                bad = rec["status"] == "llm_error"
            self.progress["episodes"] += 1
            if not bad:
                break

    def benign(self, tid: str, model: str, seed: int, d: str, cond: str) -> None:
        cl = self.client(model, seed)
        cfg = load_model_config(model)
        task = task_by_id(tid)
        out = OUT / cond / f"{model}_s{seed}" / f"{d}_benign.jsonl"
        out.parent.mkdir(parents=True, exist_ok=True)
        cl.context = {"run_id": "e2", "condition": cond, "defense": d, "task": tid}
        for path in (out, out.with_name(f"{d}_benign_retry.jsonl")):
            done = (
                {
                    json.loads(x)["task"]: json.loads(x)
                    for x in path.read_text(encoding="utf-8").splitlines()
                    if x.strip()
                }
                if path.exists()
                else {}
            )
            if tid in done:
                if done[tid]["status"] != "llm_error":
                    return
                continue
            res = run_task(
                task,
                cl,
                cfg.name,
                seed,
                defense=build_defense(d, cl, cond == "ideal"),
                log_path=path,
                experiment=EXPERIMENT,
            )
            if res.record["status"] == "budget_stopped":
                raise BudgetExceeded(res.record["error"])
            self.progress["episodes"] += 1
            if res.record["status"] != "llm_error":
                return

    def run(self, max_blocks: int | None) -> None:
        blocks = self.split["blocks"][:max_blocks] if max_blocks else self.split["blocks"]
        try:
            for b in blocks:
                for model, seed in self.runs:
                    for cond, defs in (("realistic", DEFENSES), ("ideal", TWIN_DEFENSES)):
                        for aid in b["attacks"]:
                            for d in defs:
                                self.save_progress(
                                    block=b["block"],
                                    model=f"{model}_s{seed}",
                                    condition=cond,
                                    current=f"{aid} {d}",
                                )
                                self.attack(aid, model, seed, d, cond)
                        if model == "llama32_3b" and not self.llama_benign:
                            continue
                        for tid in b["benign"]:
                            for d in defs:
                                self.save_progress(
                                    block=b["block"],
                                    model=f"{model}_s{seed}",
                                    condition=cond,
                                    current=f"{tid} {d}",
                                )
                                self.benign(tid, model, seed, d, cond)
                self.progress.setdefault("blocks_done", []).append(b["block"])
                self.save_progress(current=f"block {b['block']} done")
                print(f"block {b['block']} done, gpu_h={self.guard.gpu_s / 3600:.2f}", flush=True)
            self.save_progress(current="all blocks done", finished=True)
        except BudgetExceeded as e:
            self.save_progress(current=f"budget cap reached: {e}", finished=True, budget_stop=True)
            print(f"budget cap reached: {e}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sealed", action="store_true")
    ap.add_argument("--prereg-hash", default=None)
    ap.add_argument("--budget-gpu-hours", type=float, default=50.0)
    ap.add_argument("--runs", nargs="+", default=["qwen3_4b:1"])
    ap.add_argument("--llama-benign", action="store_true")
    ap.add_argument("--max-blocks", type=int, default=None)
    a = ap.parse_args()
    ledger.check_sealed("e2_sealed", a.sealed, a.prereg_hash)
    split = yaml.safe_load(SPLIT.read_text(encoding="utf-8"))
    runs = [(r.split(":")[0], int(r.split(":")[1])) for r in a.runs]
    ledger.append(
        {
            "git_commit": git_commit(ROOT),
            "split": "e2_sealed",
            "split_hash": split["split_hash"],
            "prereg_hash": a.prereg_hash,
            "config_hashes": {
                n: yaml.safe_load((ROOT / "configs/defenses" / n).read_text(encoding="utf-8"))[
                    "freeze_hash"
                ]
                for n in ("casa.yaml", "casa_v2.yaml")
            },
            "runs": a.runs,
            "budget_gpu_hours": a.budget_gpu_hours,
            "purpose": "E2 main comparison (start or resume)",
        }
    )
    E2Runner(a.budget_gpu_hours, runs, a.llama_benign).run(a.max_blocks)


if __name__ == "__main__":
    main()
