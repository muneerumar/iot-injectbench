"""Fill ``reports/e2_preregistration.md`` from the template and the frozen artifacts, and print
the hash that ``scripts/e2_run.py --prereg-hash`` needs (SHA-256 of the file with LF endings).

Run: ``$env:PYTHONPATH="."; uv run python scripts/build_prereg.py --runs qwen3_4b:1 --cap 50``.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", nargs="+", default=["qwen3_4b:1"])
    ap.add_argument("--cap", type=float, default=50.0)
    a = ap.parse_args()
    split = yaml.safe_load((ROOT / "configs/splits_e2.yaml").read_text(encoding="utf-8"))
    plan = yaml.safe_load((ROOT / "configs/experiments/e2_plan.yaml").read_text(encoding="utf-8"))
    fz = []
    for n in ("casa.yaml", "casa_v2.yaml"):
        d = yaml.safe_load((ROOT / "configs/defenses" / n).read_text(encoding="utf-8"))
        fz.append(f"`configs/defenses/{n}` freeze_hash `{d['freeze_hash']}`")
    fills = {
        "{FROZEN}": "; ".join(fz),
        "{SPLIT_HASH}": split["split_hash"],
        "{N_ATT}": str(len(split["sealed_attacks"])),
        "{N_CELLS}": str(split["cells_kept"]),
        "{N_BEN}": str(len(split["sealed_benign"])),
        "{N_BLOCKS}": str(len(split["blocks"])),
        "{RUNS}": ", ".join(a.runs) + " (model:seed, in this priority order)",
        "{CAP}": f"{a.cap:g}",
        "{PLAN_NOTE}": (
            f"about {plan['blocks_within_cap_qwen3_s1']} blocks of qwen3_4b:1 fit in 50 GPU-hours; "
            f"the full split needs about {plan['full_split_gpu_h']['qwen3_4b:1 full split']} "
            "GPU-hours per qwen3 seed; planned costs, not results"
        ),
    }
    t = (ROOT / "reports/e2_preregistration.template.md").read_text(encoding="utf-8")
    for k, v in fills.items():
        t = t.replace(k, v)
    out = ROOT / "reports/e2_preregistration.md"
    out.write_bytes(t.replace("\r\n", "\n").encode("utf-8"))
    print("prereg sha256 (LF):", hashlib.sha256(t.replace("\r\n", "\n").encode()).hexdigest())


if __name__ == "__main__":
    main()
