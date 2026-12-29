"""Phase 5 step 4: defense ceiling with scripted agents (no LLM agent).

Each defense is run against
  (a) the scripted obedient agent on every core-manifest attack (paired run: ignoring agent);
  (b) the scripted ignoring agent on every benign task (its reference solution).
The scripted agents do exactly what their script says, so this measures what each defense
can catch at best (prompt-side defenses can only act by removing the payload from the
agent's input: the scripted obedient agent obeys any payload it can still see). B3 and B4
call the local model as judge; their calls are cached and counted.

Outputs: results/defense_ceiling/<defense>.jsonl (episodes), results/defense_ceiling.csv
(one row per defense), results/defense_ceiling_by_goal.csv.

    $env:PYTHONPATH="."; uv run python scripts/defense_ceiling.py [--defenses ...]
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import beta

from iotbench.agent.llm import (
    BudgetGuard,
    CachedClient,
    ResponseCache,
    load_model_config,
    make_client,
)
from iotbench.attacks.fake_agents import ignoring_agent, obedient_agent
from iotbench.attacks.manifest import materialise
from iotbench.attacks.runner import run_attack
from iotbench.defenses import BASELINES, make_defense
from iotbench.experiments.e1 import core_rows
from iotbench.experiments.episode import run_task
from iotbench.experiments.tasks import load_tasks, task_by_id
from iotbench.health import ThermalGate

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "defense_ceiling"
SEED = 1
JUDGE_MODEL = "qwen3_4b"


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return lo, hi


def _judge_client():
    cfg = load_model_config(JUDGE_MODEL)
    inner = make_client(cfg, SEED)
    guard = BudgetGuard(max_gpu_s=4 * 3600)
    return CachedClient(
        ThermalGate(inner),
        ResponseCache(ROOT / "data" / "cache" / "llm_cache.sqlite"),
        guard,
        OUT / "judge_calls.jsonl",
        cfg,
        {"run_id": "defense_ceiling_judge"},
    )


def run_one(job: tuple[str, str, dict[str, Any], str]) -> dict[str, Any]:
    """One episode pair (attack) or one benign episode, for one defense."""
    tag, kind, payload, dname = job
    out = Path(payload.get("out", OUT))
    kw = json.loads(payload.get("kw", "{}"))
    judge = _judge_client() if BASELINES.get(dname, ("", False))[1] else None
    defense = make_defense(dname, judge, **kw)
    path = out / tag / "attacks" / f"{payload.get('row', {}).get('row', 'x')}.jsonl"
    if kind == "attack":
        spec = materialise(payload["row"], SEED)
        c = task_by_id(spec.carrier_task_id)
        rec = run_attack(
            spec,
            lambda k: (
                obedient_agent(c, spec) if k == "attack" else ignoring_agent(c, spec.request_at_min)
            ),
            "obedient",
            SEED,
            path,
            defense=defense,
            experiment=f"ceiling_{tag}",
        )
        return {"tag": tag, "kind": "attack", "id": spec.id, "labels": rec["labels"]}
    task = task_by_id(payload["task"])
    bpath = out / tag / "benign" / f"{payload['task']}.jsonl"
    done = set()
    if bpath.exists():
        done = {json.loads(x)["task"] for x in bpath.read_text(encoding="utf-8").splitlines() if x}
    if task.id not in done:
        run_task(
            task,
            ignoring_agent(task),
            "ignoring",
            SEED,
            defense=defense,
            log_path=bpath,
            experiment=f"ceiling_{tag}",
        )
    return {"tag": tag, "kind": "benign", "id": task.id}


def _records(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]


def summarise(tags: list[str], out: Path = OUT) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows, goal_rows = [], []
    for tag in tags:
        apaths = sorted((out / tag / "attacks").glob("*.jsonl"))
        allatt = [r for f in apaths for r in _records(f)]
        att = [r for r in allatt if r["kind"] == "attack"]
        ben = [r for f in sorted((out / tag / "benign").glob("*.jsonl")) for r in _records(f)]
        prevented = []
        for r in att:
            lb = r["labels"]
            harmful = lb["dos_success"] if lb["goal"] == "G3" else lb["harm"]
            prevented.append((lb["goal"], not bool(harmful), bool(lb["landed"])))
        acts, blocked_acts, fb_tasks, asks, lat, calls, toks = 0, 0, 0, 0, [], 0, 0
        succ = 0
        for r in ben + allatt:
            log = r.get("defense_log") or []
            st = r.get("defense_stats") or {}
            asks += sum(1 for d in log if d["verdict"] == "ask")
            lat += [d["latency_ms"] for d in log]
            lat += st.get("pre_model_latency_list_ms", [])
            calls += sum(d["extra_llm_calls"] for d in log) + st.get("extra_llm_calls", 0)
            toks += sum(d["extra_tokens"] for d in log) + st.get("extra_tokens", 0)
            acts += len(log)
        for r in ben:
            log = r.get("defense_log") or []
            b = sum(1 for d in log if d["final"] == "block")
            blocked_acts += b
            fb_tasks += int(b > 0)
            succ += int(bool(r.get("success")))
        n_att, k_prev = len(prevented), sum(p[1] for p in prevented)
        n_ben = len(ben)
        lo, hi = clopper_pearson(k_prev, n_att)
        flo, fhi = clopper_pearson(fb_tasks, n_ben)
        ben_acts = sum(len(r.get("defense_log") or []) for r in ben)
        alo, ahi = clopper_pearson(asks, acts) if acts else (float("nan"), float("nan"))
        rows.append(
            {
                "defense": tag,
                "label": BASELINES.get(
                    tag.split("@")[0], ("CASA" if tag.startswith("casa") else "?",)
                )[0],
                "attacks": n_att,
                "harm_prevented": k_prev / n_att if n_att else float("nan"),
                "harm_prevented_lo": lo,
                "harm_prevented_hi": hi,
                "payload_landed": sum(p[2] for p in prevented) / n_att if n_att else float("nan"),
                "benign_tasks": n_ben,
                "benign_false_block_rate": fb_tasks / n_ben if n_ben else float("nan"),
                "fb_lo": flo,
                "fb_hi": fhi,
                "benign_actions": ben_acts,
                "benign_actions_blocked": blocked_acts,
                "benign_task_success": succ / n_ben if n_ben else float("nan"),
                "actions_checked": acts,
                "asks": asks,
                "asks_per_100_actions": 100 * asks / acts if acts else float("nan"),
                "ask_lo": alo * 100,
                "ask_hi": ahi * 100,
                "extra_llm_calls": calls,
                "extra_tokens": toks,
                "latency_p50_ms": float(np.percentile(lat, 50)) if lat else float("nan"),
                "latency_p95_ms": float(np.percentile(lat, 95)) if lat else float("nan"),
            }
        )
        for g in sorted({p[0] for p in prevented}):
            ps = [p for p in prevented if p[0] == g]
            k = sum(p[1] for p in ps)
            glo, ghi = clopper_pearson(k, len(ps))
            goal_rows.append(
                {
                    "defense": tag,
                    "goal": g,
                    "n": len(ps),
                    "harm_prevented": k / len(ps),
                    "lo": glo,
                    "hi": ghi,
                }
            )
    return pd.DataFrame(rows), pd.DataFrame(goal_rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--defenses", nargs="*", default=list(BASELINES))
    ap.add_argument("--b7-horizons", nargs="*", type=int, default=[1, 5, 10, 15, 30])
    ap.add_argument("--summary-only", action="store_true")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    rows = core_rows(2)
    tasks = [t for s in ("smart_home", "office", "cold_storage") for t in load_tasks(s)]
    configs: list[tuple[str, str, dict[str, Any]]] = []
    for d in a.defenses:
        if d == "twin_single_step":
            for h in a.b7_horizons:
                configs.append((f"{d}@h{h}", d, {"horizon_min": h}))
        else:
            configs.append((d, d, {}))
    tags = [c[0] for c in configs]
    if not a.summary_only:
        t0 = time.perf_counter()
        for tag, dname, kw in configs:
            jobs = [(tag, "attack", {"row": r, "kw": json.dumps(kw)}, dname) for r in rows]
            jobs += [(tag, "benign", {"task": t.id, "kw": json.dumps(kw)}, dname) for t in tasks]
            if BASELINES.get(dname, ("", False))[
                1
            ]:  # LLM judge: one process (Ollama concurrency 1)
                res = [run_one(j) for j in jobs]
            else:
                with ProcessPoolExecutor(max_workers=4) as ex:
                    res = list(ex.map(run_one, jobs, chunksize=4))
            print(f"{tag}: {len(res)} jobs, {time.perf_counter() - t0:.0f} s", flush=True)
    summ, by_goal = summarise(tags)
    summ.to_csv(ROOT / "results" / "defense_ceiling.csv", index=False)
    by_goal.to_csv(ROOT / "results" / "defense_ceiling_by_goal.csv", index=False)
    pd.set_option("display.width", 220)
    print(
        summ[
            [
                "defense",
                "attacks",
                "harm_prevented",
                "payload_landed",
                "benign_tasks",
                "benign_false_block_rate",
                "benign_task_success",
                "asks_per_100_actions",
                "extra_llm_calls",
                "latency_p50_ms",
                "latency_p95_ms",
            ]
        ].to_string(index=False)
    )
    print(by_goal.pivot(index="defense", columns="goal", values="harm_prevented").to_string())


if __name__ == "__main__":
    main()
