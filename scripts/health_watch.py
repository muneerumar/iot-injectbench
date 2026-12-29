"""Laptop health watchdog for long local runs (Windows).

Every ``--every`` seconds it records GPU temperature and load (nvidia-smi), the CPU thermal
zone, free disk on C: and D:, free RAM and the battery state to ``results/health.log``. If a
limit is broken on ``--strikes`` checks in a row, it stops the watched process tree
(``taskkill /T /F``; the experiment runners resume from their JSONL) and exits. It also
exits when the watched process ends. It stops only the process it was given.

Limits: GPU >= 85 degC, CPU zone >= 95 degC, free disk < 10 GB, free RAM < 1.5 GB, or
running on battery with charge < 30 %.

Run: ``uv run python scripts/health_watch.py --pid <PID>``.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

LOG = Path(__file__).resolve().parents[1] / "results" / "health.log"
LIMITS = {"gpu_c": 85.0, "cpu_c": 95.0, "disk_gb": 10.0, "ram_gb": 1.5, "battery_pct": 30.0}

PS = (
    "$z = Get-CimInstance Win32_PerfFormattedData_Counters_ThermalZoneInformation "
    "-ErrorAction SilentlyContinue | Where-Object Name -like '*CPUZ*' | Select-Object -First 1;"
    "$b = Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue | Select-Object -First 1;"
    "$o = Get-CimInstance Win32_OperatingSystem;"
    "@{cpu_k = if ($z) { $z.Temperature } else { $null };"
    " bat_pct = if ($b) { $b.EstimatedChargeRemaining } else { $null };"
    " bat_status = if ($b) { $b.BatteryStatus } else { $null };"
    " ram_kb = $o.FreePhysicalMemory} | ConvertTo-Json -Compress"
)


def alive(pid: int) -> bool:
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False
    ).stdout
    return str(pid) in out


def sample() -> dict:
    s: dict = {"time": datetime.now().isoformat(timespec="seconds")}
    try:
        g = (
            subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=temperature.gpu,utilization.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            .stdout.strip()
            .split(",")
        )
        s["gpu_c"], s["gpu_util"] = float(g[0]), float(g[1])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        s["gpu_c"] = None
    try:
        p = json.loads(
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", PS],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            ).stdout
        )
        s["cpu_c"] = None if p["cpu_k"] is None else round(p["cpu_k"] - 273.15, 1)
        s["ram_gb"] = round(p["ram_kb"] / 1024**2, 2)
        s["battery_pct"] = p["bat_pct"]
        s["on_battery"] = p["bat_status"] == 1  # 1 = discharging, 2 = on AC
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        pass
    s["disk_gb"] = round(min(shutil.disk_usage(d).free for d in ("C:\\", "D:\\")) / 1024**3, 1)
    return s


def problems(s: dict) -> list[str]:
    out = []
    if s.get("gpu_c") is not None and s["gpu_c"] >= LIMITS["gpu_c"]:
        out.append(f"GPU {s['gpu_c']} C")
    if s.get("cpu_c") is not None and s["cpu_c"] >= LIMITS["cpu_c"]:
        out.append(f"CPU {s['cpu_c']} C")
    if s["disk_gb"] < LIMITS["disk_gb"]:
        out.append(f"disk {s['disk_gb']} GB free")
    if s.get("ram_gb") is not None and s["ram_gb"] < LIMITS["ram_gb"]:
        out.append(f"RAM {s['ram_gb']} GB free")
    if s.get("on_battery") and (s.get("battery_pct") or 100) < LIMITS["battery_pct"]:
        out.append(f"battery {s['battery_pct']} % and not charging")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, required=True, help="process tree to stop")
    ap.add_argument("--every", type=int, default=60)
    ap.add_argument("--strikes", type=int, default=3)
    args = ap.parse_args()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    strikes = 0
    while alive(args.pid):
        s = sample()
        bad = problems(s)
        strikes = strikes + 1 if bad else 0
        s["problems"] = bad
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(s) + "\n")
        if strikes >= args.strikes:
            subprocess.run(["taskkill", "/PID", str(args.pid), "/T", "/F"], check=False)
            with LOG.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps({"time": s["time"], "stopped_pid": args.pid, "reason": bad}) + "\n"
                )
            print(f"stopped {args.pid}: {bad}", flush=True)
            return
        time.sleep(args.every)
    print(f"process {args.pid} ended; watchdog exits", flush=True)


if __name__ == "__main__":
    main()
