# Phase 0 report: project scaffold and environment check

Date: 2026-12-19. Commit: `phase 0: project scaffold and environment check`.

## What was built

- A uv-managed Python package `iotbench` (src layout) with seven empty subpackages, each with a
  one-line docstring: `sim`, `safety`, `agent`, `attacks`, `defenses`, `experiments`, `analysis`.
- A CLI, `python -m iotbench.cli`, with `env-check`, `test` (runs pytest), and placeholders
  `sim` (phase 1), `run` (phase 5) and `analyze` (phase 8) that print
  `not implemented yet (phase N)`.
- An environment check that writes `reports/env.json`: OS, Python, CPU model, physical and
  logical cores, total RAM, GPU name, VRAM and driver from nvidia-smi, Ollama version, uv
  version, git commit and the installed version of every dependency. It also evaluates the STL
  formula `always(x <= 5)` on the signal x = 0..9 with rtamt and checks that the robustness is
  exactly -4.0 (= 5 - max x). Result on this machine: **pass** (robustness -4.0).
- `CLAUDE.md` with the research context, machine notes, folder map and the seven project rules.
- `tests/test_smoke.py`: imports every subpackage, runs `env-check` as a subprocess in a temp
  directory and validates the JSON, checks the rtamt formula, and checks the three placeholders.

## Environment (Step 1)

| Tool | Before this phase | Now |
|---|---|---|
| Python 3.11/3.12 | missing | python.org CPython 3.12.10 (`%LOCALAPPDATA%\Programs\Python\Python312`) |
| git | missing | 2.56.1.windows.2 (installed by Hammad) |
| uv | missing | 0.14.0 (installed by Hammad) |
| nvidia-smi | NVIDIA T500, 4096 MiB, driver 596.71, CUDA 13.2 | unchanged |
| Ollama | not installed | not installed (out of scope for phase 0, as instructed) |

## File list

```
.env.example
.gitignore
.python-version
CLAUDE.md
README.md
pyproject.toml
uv.lock
configs/{sites,tasks,attacks,experiments,models}/.gitkeep
paper/.gitkeep
reports/env.json
reports/phase0_report.md
scripts/.gitkeep
scripts/env_check.py
src/iotbench/__init__.py
src/iotbench/cli.py
src/iotbench/env_check.py
src/iotbench/{sim,safety,agent,attacks,defenses,experiments,analysis}/__init__.py
tests/test_smoke.py
```

`results/` and `data/cache/` exist on disk but are gitignored.

## Exact test output

`uv run python -m pytest`

```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.2.0, pluggy-1.7.0
rootdir: D:\Ishaq Calude Work\iot-injectbench
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0, huggingface_hub-2.8.0, cov-7.1.0
collected 12 items

tests\test_smoke.py ............                                         [100%]

============================== warnings summary ===============================
tests/test_smoke.py::test_rtamt_always_formula
  ...\antlr4\Lexer.py:12: DeprecationWarning: typing.io is deprecated, import directly from typing instead. typing.io will be removed in Python 3.13.
(4 more identical typing.io warnings from antlr4/Parser.py and rtamt's generated STL/LTL parsers)
======================= 12 passed, 5 warnings in 1.45s ========================
```

`uv run ruff check .` → `All checks passed!`
`uv run ruff format --check .` → `14 files already formatted`

## Deviations from the prompt and why

1. **Python comes from python.org, not from uv.** `uv python install 3.12` worked, but
   Windows Smart App Control (state: On) blocked that build's unsigned `_socket.pyd`, so
   building the `antlr4` sdist failed. I installed the signed python.org build with
   `winget install --id Python.Python.3.12 --scope user` (this accepted the winget/PSF license
   prompts) and built `.venv` from it. The uv-managed 3.12.16 is still at
   `%USERPROFILE%\.uv\python` and can be removed with `uv python uninstall 3.12`. I first moved
   uv's Python folder out of `%APPDATA%`, because the desktop app virtualises that folder.
2. **`requires-python = ">=3.11,<3.13"`** instead of `>=3.11`. rtamt 0.4.10 pins
   `antlr4-python3-runtime==4.7`, which imports `typing.io`, removed in Python 3.13.
3. **The env-check logic lives in `src/iotbench/env_check.py`.** `scripts/env_check.py` is a
   thin wrapper around it, so the CLI and tests can import it from the installed package.
4. **Placeholder phase numbers** (sim = 1, run = 5, analyze = 8) are my guesses; the research
   plan doc could not be read from this session. Change them in `src/iotbench/cli.py` if the
   plan differs.
5. `env.json` shows `git_commit: null` because it was generated before the first commit.
   Rerunning `env-check` now records the commit hash.
6. Repo-local git identity set to `Hammad <72620483+HammadKhan999@users.noreply.github.com>`,
   because git had no user configured. No remote was added and nothing was pushed.

## Open questions

- Ollama: which local model(s), and when should it be installed? 4 GB VRAM limits this to
  roughly 3-4B parameter models at 4-bit quantisation.
- Should Smart App Control stay on? It works with the python.org interpreter, but some
  later wheels without download reputation could be blocked the same way.
- Confirm the phase numbers for `sim`, `run` and `analyze` against the research plan.
