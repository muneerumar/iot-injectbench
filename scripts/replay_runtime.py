"""Offline replay of real-model benign runs under runtime provenance labels (experiment P,
secondary analysis in ``reports/provenance_plan.md``). CPU only; no model is called.

Each stored benign task episode of E2 (qwen3:4b, realistic twin) and E3-D (llama3.2:3b) is run
again with the same defense wrapped in ``ProvenanceArm(mode="runtime_new")``. The model's
answers come from the response cache; the first answer not in the cache (because a changed
decision changed what the model saw) ends the replay of that episode. Reported per defense:
clean actions decided before the end, and the actions whose final decision changed from the
stored run (allow -> block is the false-block cost of runtime labels).

Output: ``results/provenance/replay_runtime.csv``.
Run: ``$env:PYTHONPATH="."; uv run python scripts/replay_runtime.py``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from iotbench.agent.llm import (  # noqa: E402
    CachedClient,
    LLMError,
    ResponseCache,
    load_model_config,
    make_client,
)
from iotbench.defenses.provenance import ProvenanceArm  # noqa: E402
from iotbench.experiments.episode import run_task  # noqa: E402
from iotbench.experiments.tasks import task_by_id  # noqa: E402
from iotbench.health import ThermalGate  # noqa: E402

OUT = ROOT / "results" / "provenance" / "replay_runtime.csv"
SCRATCH = ROOT / "results" / "provenance" / "replay_runtime"
RUNS = {
    "E2": (ROOT / "results/e2/realistic/qwen3_4b_s1", "qwen3_4b", 1),
    "E3-D": (ROOT / "results/e3/d/main/llama32_3b_s1", "llama32_3b", 1),
}
DEFENSES = ("fides_taint_strict", "role_gate", "casa", "casa_v2")


class DivergedError(LLMError):  # recorded by run_task as an llm_error; the log is kept
    pass


class NoCall:
    """Same identity as the real client (so cache keys match); never calls the model."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def chat(self, *a: Any, **k: Any) -> Any:
        raise DivergedError("not in cache")


def builder(exp: str):
    if exp == "E2":
        import e2_run

        return lambda d, cl: e2_run.build_defense(d, cl, False)
    import e3_run

    return e3_run.build_defense


def main() -> None:
    cache = ResponseCache(ROOT / "data" / "cache" / "llm_cache.sqlite")
    SCRATCH.mkdir(parents=True, exist_ok=True)
    rows = []
    for exp, (base, model, seed) in RUNS.items():
        cfg = load_model_config(model)
        cl = CachedClient(
            ThermalGate(NoCall(make_client(cfg, seed))),
            cache,
            None,
            SCRATCH / f"calls_{model}.jsonl",
            cfg,
            {"run_id": "replay"},
        )
        build = builder(exp)
        for d in DEFENSES:
            p = base / f"{d}_benign.jsonl"
            if not p.exists():
                continue
            stored = [
                json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()
            ]
            stored = [r for r in stored if r["status"] != "llm_error"]
            n_act = n_cmp = changed = to_block = full = 0
            for r in stored:
                task = task_by_id(r["task"])
                arm = ProvenanceArm(build(d, cl), mode="runtime_new")
                log = SCRATCH / f"{exp}_{d}.jsonl"
                try:
                    res = run_task(
                        task,
                        cl,
                        cfg.name,
                        seed,
                        defense=arm,
                        log_path=log,
                        experiment="replay_runtime",
                    )
                    new = res.record.get("defense_log") or []
                    full += res.record["status"] not in ("llm_error",)
                except DivergedError:
                    new = []
                old = r.get("defense_log") or []
                n_act += len(old)
                for a, b in zip(old, new, strict=False):
                    n_cmp += 1
                    if a["final"] != b["final"]:
                        changed += 1
                        to_block += a["final"] == "allow" and b["final"] == "block"
                        break  # later decisions follow a different history
            rows.append(
                {
                    "experiment": exp,
                    "defense": d,
                    "episodes": len(stored),
                    "replayed_to_end": full,
                    "stored_clean_actions": n_act,
                    "compared_actions": n_cmp,
                    "changed": changed,
                    "allow_to_block": to_block,
                }
            )
            print(rows[-1], flush=True)
    pd.DataFrame(rows).to_csv(OUT, index=False)


if __name__ == "__main__":
    main()
