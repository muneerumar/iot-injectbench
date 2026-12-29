"""Phase 0 smoke tests: package imports, env-check CLI and the rtamt STL sanity formula."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from iotbench.cli import main
from iotbench.env_check import STL_EXPECTED_ROBUSTNESS, stl_sanity_check

SUBPACKAGES = ("sim", "safety", "agent", "attacks", "defenses", "experiments", "analysis")


@pytest.mark.parametrize("name", SUBPACKAGES)
def test_subpackage_imports_with_docstring(name: str) -> None:
    module = importlib.import_module(f"iotbench.{name}")
    assert module.__doc__ and module.__doc__.strip()


def test_env_check_cli_in_temp_dir(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "iotbench.cli", "env-check"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    record = json.loads((tmp_path / "reports" / "env.json").read_text(encoding="utf-8"))
    for key in ("os", "python", "cpu", "ram_total_gib", "gpus", "dependencies"):
        assert key in record
    assert record["cpu"]["logical_cores"] >= record["cpu"]["physical_cores"] >= 1
    assert record["dependencies"]["rtamt"] is not None
    assert record["rtamt_stl_check"]["status"] == "pass"


def test_rtamt_always_formula() -> None:
    result = stl_sanity_check()
    assert result["passed"], result.get("error")
    assert result["robustness"] == pytest.approx(STL_EXPECTED_ROBUSTNESS)
    assert STL_EXPECTED_ROBUSTNESS == -4.0


@pytest.mark.parametrize(("cmd", "phase"), [("run", 7), ("analyze", 8)])
def test_placeholders(cmd: str, phase: int, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([cmd]) == 0
    assert f"not implemented yet (phase {phase})" in capsys.readouterr().out
