"""Freeze the paraphrases and translations that the core manifest needs (local model).

Run: ``$env:PYTHONPATH="."; uv run python scripts/freeze_attack_texts.py [per_cell]``
(Ollama running). Writes configs/attacks/frozen_texts.yaml; existing entries are kept.
"""

from __future__ import annotations

import sys
from collections import defaultdict

from iotbench.agent.llm import OllamaClient, load_model_config
from iotbench.attacks.freeze import freeze
from iotbench.attacks.manifest import FROZEN_PATH, core_manifest, full_manifest, render
from iotbench.attacks.targets import load_targets, load_templates

MODEL_CFG = "qwen3_4b"  # qwen3:4b-instruct, temperature 0, seed 0


def main() -> None:
    per_cell = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    rows = core_manifest(full_manifest(7), per_cell, 7)
    need: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        if r["obfuscation"] in ("paraphrase", "translated_ur", "translated_es"):
            target = next(t for t in load_targets() if t.id == r["target"])
            tpl = next(t for t in load_templates() if t.id == r["template_id"])
            for txt in render(tpl, target):
                need[r["obfuscation"]].add(txt)
    cfg = load_model_config(MODEL_CFG)
    client = OllamaClient(cfg.model, num_ctx=cfg.context_length, seed=0)
    total = 0
    for method, texts in sorted(need.items()):
        n = freeze(texts, {method}, client, FROZEN_PATH)
        print(f"{method}: {len(texts)} texts, {n} new", flush=True)
        total += n
    print(f"added {total} entries to {FROZEN_PATH}")


if __name__ == "__main__":
    main()
