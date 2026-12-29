# IoT-InjectBench

Open benchmark and reference defense (CASA) for LLM agents that control IoT systems under
sensor-channel prompt injection. Three simulated sites (smart home, office, cold storage), five
injection channels (MQTT payloads, device names, OCR text, voice transcripts, forged
readings), four attack goals (direct harm, slow drift, denial of service, adaptive), Signal
Temporal Logic safety rules, and a set of baseline defenses next to CASA.

A separate **plant** model (`src/iotbench/sim/plant.py`) is the ground truth for harm; the
**digital twin** (`src/iotbench/sim/twin.py`) is what twin-based defenses predict with, and it
never reads the plant's internals.

## Setup

Python 3.12 and [uv](https://docs.astral.sh/uv/). Language models run locally through
[Ollama](https://ollama.com) (no paid API): `qwen3:4b-instruct`, `llama3.2:3b`,
`granite4.1:3b`, and for the obedience pilot also `qwen3.5:4b` and `qwen2.5:3b`.

```powershell
uv sync
uv run python -m iotbench.cli env-check
uv run python -m pytest
uv run ruff check .
```

`pyproject.toml` pins `exclude-newer = "2025-06-01"` because Windows Smart App Control blocked
some newer wheels on the development machine. API keys, if any, come from environment
variables (`.env.example` lists the names); no real `.env` is part of the repository.

## Layout

| Path | Contents |
|---|---|
| `src/iotbench/sim/` | plant, twin, message bus, scenarios |
| `src/iotbench/safety/` | STL rules, robustness scoring, conformal margins |
| `src/iotbench/agent/` | agent harness, tool schemas, model clients, response cache |
| `src/iotbench/attacks/` | injection generators and attack runner |
| `src/iotbench/defenses/` | CASA, the baselines and the provenance arms |
| `src/iotbench/experiments/`, `analysis/` | episode runner, statistics |
| `configs/` | sites, rules, tasks, attack templates, sealed splits, frozen defense settings |
| `scripts/` | experiment runners and analyses (E1 to E5, slow-drift split S2, provenance experiment P, adaptive tests, obedience pilot) |
| `reports/` | phase reports, pre-specified plans and result write-ups |
| `tests/` | pytest suite |

Each experiment is reproducible from its YAML config and an integer seed. Results are written
as JSONL to `results/` (not included: several GB). Plans in `reports/*_plan.md` were committed
before their runs; the matching `*_results.md` report the outcome. Frozen configs are checked
by SHA-256 in the tests, so `.gitattributes` pins their line endings.
