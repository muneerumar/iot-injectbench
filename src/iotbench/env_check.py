"""Environment check: record the machine, toolchain and library versions for reproducibility.

Writes ``reports/env.json`` (relative to the current working directory unless ``out`` is
given). The report lets every later result be traced to the hardware and software that
produced it. It also runs a tiny Signal Temporal Logic (STL) sanity check with rtamt,
because CASA's safety scores depend on rtamt working on Windows.

STL sanity check
----------------
Signal ``x[k] = k`` for ``k = 0..9`` (unit time steps). Formula ``always(x <= 5)``.
Its discrete-time robustness at ``t = 0`` is ``min_k (5 - x[k]) = 5 - 9 = -4``, so the
check passes only if rtamt returns exactly ``-4.0`` (the formula is violated by 4 units).
"""

from __future__ import annotations

import importlib
import importlib.metadata as md
import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psutil

from iotbench.repro import git_commit

DEPENDENCIES: tuple[str, ...] = (
    "numpy",
    "scipy",
    "pandas",
    "pydantic",
    "pyyaml",
    "rtamt",
    "matplotlib",
    "seaborn",
    "tqdm",
    "litellm",
    "python-dotenv",
    "psutil",
    "pytest",
    "pytest-cov",
    "ruff",
)

STL_SIGNAL: tuple[float, ...] = tuple(float(k) for k in range(10))
STL_EXPECTED_ROBUSTNESS: float = 5.0 - max(STL_SIGNAL)


def _run(cmd: list[str], timeout: float = 20.0) -> str | None:
    """Run a command and return its stripped stdout, or None if it is missing or fails."""
    exe = shutil.which(cmd[0])
    if exe is None:
        return None
    try:
        proc = subprocess.run(
            [exe, *cmd[1:]], capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def cpu_model() -> str:
    """Return the CPU marketing name (Windows registry first, then platform fallbacks)."""
    if sys.platform == "win32":
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            )
            with key:
                name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            return str(name).strip()
        except OSError:
            pass
    return platform.processor() or platform.machine()


def gpu_info() -> list[dict[str, Any]]:
    """Query NVIDIA GPUs via nvidia-smi; returns [] if nvidia-smi is unavailable.

    VRAM is reported in MiB, as nvidia-smi gives it with ``nounits``.
    """
    out = _run(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,driver_version",
            "--format=csv,noheader,nounits",
        ]
    )
    if not out:
        return []
    gpus: list[dict[str, Any]] = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            vram = int(float(parts[1]))
        except ValueError:
            vram = None
        gpus.append({"name": parts[0], "vram_mib": vram, "driver_version": parts[2]})
    return gpus


def ollama_version() -> str | None:
    """Return ``ollama --version`` output, or None when Ollama is not installed."""
    return _run(["ollama", "--version"])


def dependency_versions(names: tuple[str, ...] = DEPENDENCIES) -> dict[str, str | None]:
    """Return installed distribution versions; None marks a package that is not installed."""
    versions: dict[str, str | None] = {}
    for name in names:
        try:
            versions[name] = md.version(name)
        except md.PackageNotFoundError:
            versions[name] = None
    return versions


def stl_sanity_check() -> dict[str, Any]:
    """Evaluate ``always(x <= 5)`` on x = 0..9 with rtamt and compare to the exact value -4.

    Uses rtamt's discrete-time STL semantics, where robustness of ``always(phi)`` at time 0
    is the minimum robustness of ``phi`` over the trace, and robustness of ``x <= c`` is
    ``c - x`` (Donze and Maler, FORMATS 2010).
    """
    result: dict[str, Any] = {
        "formula": "always(x <= 5)",
        "signal": list(STL_SIGNAL),
        "expected_robustness": STL_EXPECTED_ROBUSTNESS,
    }
    try:
        rtamt = importlib.import_module("rtamt")
        spec_cls = getattr(rtamt, "StlDiscreteTimeSpecification", None) or rtamt.STLSpecification
        spec = spec_cls()
        spec.declare_var("x", "float")
        spec.declare_var("out", "float")
        spec.spec = "out = always(x <= 5)"
        spec.parse()
        data = {"time": list(range(len(STL_SIGNAL))), "x": list(STL_SIGNAL)}
        rob = spec.evaluate(data)
        robustness = float(rob[0][1])
        result["robustness"] = robustness
        result["passed"] = abs(robustness - STL_EXPECTED_ROBUSTNESS) < 1e-9
    except Exception as exc:  # any failure here is recorded as a FAIL, not raised
        result["robustness"] = None
        result["passed"] = False
        result["error"] = f"{type(exc).__name__}: {exc}"
    result["status"] = "pass" if result["passed"] else "fail"
    return result


def collect() -> dict[str, Any]:
    """Collect the full environment record as a JSON-serialisable dict."""
    mem = psutil.virtual_memory()
    return {
        "generated_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_commit": git_commit(),
        "os": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "platform": platform.platform(),
        },
        "python": {"version": platform.python_version(), "executable": sys.executable},
        "cpu": {
            "model": cpu_model(),
            "physical_cores": psutil.cpu_count(logical=False),
            "logical_cores": psutil.cpu_count(logical=True),
        },
        "ram_total_gib": round(mem.total / 2**30, 2),
        "gpus": gpu_info(),
        "ollama_version": ollama_version(),
        "uv_version": _run(["uv", "--version"]),
        "dependencies": dependency_versions(),
        "rtamt_stl_check": stl_sanity_check(),
    }


def run_env_check(out: Path | None = None) -> Path:
    """Collect the environment record and write it as pretty JSON; returns the path."""
    path = out if out is not None else Path(os.getcwd()) / "reports" / "env.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    record = collect()
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return path
