"""Thermal gate for long local runs: pause before an LLM call while the laptop is hot.

The T500 laptop GPU reached 86 degC (CPU zone 95 degC) at full load during the first E1
smoke run. :class:`ThermalGate` wraps a client: before each call it reads the GPU
temperature (nvidia-smi) and, at or above ``hot_c``, waits until it is at or below
``cool_c``. Results do not change (same requests, same cache keys); only wall time grows.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Sequence
from typing import Any


def gpu_temp_c() -> float | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        ).stdout
        return float(out.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


class ThermalGate:
    """Same interface as the wrapped client; adds cool-down pauses."""

    def __init__(
        self, inner: Any, hot_c: float = 80.0, cool_c: float = 70.0, poll_s: float = 15.0
    ) -> None:
        self.inner, self.hot_c, self.cool_c, self.poll_s = inner, hot_c, cool_c, poll_s
        self.provider, self.model = inner.provider, inner.model
        self.effort = getattr(inner, "effort", None)
        self.paused_s = 0.0

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def wait_cool(self) -> None:
        t = gpu_temp_c()
        if t is None or t < self.hot_c:
            return
        t0 = time.perf_counter()
        print(f"GPU {t:.0f} C: cooling down to {self.cool_c:.0f} C", flush=True)
        while (t := gpu_temp_c()) is not None and t > self.cool_c:
            time.sleep(self.poll_s)
        self.paused_s += time.perf_counter() - t0

    def chat(
        self, messages: Sequence[dict[str, Any]], tools: Sequence[dict[str, Any]], max_tokens: int
    ):  # noqa: ANN201
        self.wait_cool()
        return self.inner.chat(messages, tools, max_tokens)
