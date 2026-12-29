"""Run a resumable command until it finishes, keeping the laptop within safe limits.

Health is sampled every minute (see ``health_watch.py``). When a limit is broken on 3
checks in a row, the command's process tree is stopped, the supervisor waits until the
laptop is healthy again (GPU <= 70 degC, CPU zone <= 80 degC, no other problem), and the
command is started again; the experiment runners resume from their JSONL. A command that
exits with an error is restarted too (at most ``--max-restarts`` times). ``--adopt PID``
watches an already running copy first.

Run: ``uv run python scripts/run_supervised.py [--adopt PID] -- uv run python -m iotbench.cli ...``
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from health_watch import LOG, alive, problems, sample  # noqa: E402

COOL = {"gpu_c": 70.0, "cpu_c": 80.0}


def log(d: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(d) + "\n")
    print(json.dumps(d), flush=True)


def healthy_and_cool(s: dict) -> bool:
    return (
        not problems(s)
        and (s.get("gpu_c") is None or s["gpu_c"] <= COOL["gpu_c"])
        and (s.get("cpu_c") is None or s["cpu_c"] <= COOL["cpu_c"])
    )


def watch(pid: int, every: int, strikes_needed: int) -> str:
    """'done' when the process ends by itself, 'stopped' when stopped for health."""
    strikes = 0
    while alive(pid):
        s = sample()
        s["problems"] = bad = problems(s)
        strikes = strikes + 1 if bad else 0
        log(s)
        if strikes >= strikes_needed:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], check=False)
            log({"time": s["time"], "stopped_pid": pid, "reason": bad})
            return "stopped"
        time.sleep(every)
    return "done"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--adopt", type=int, default=None)
    ap.add_argument("--every", type=int, default=60)
    ap.add_argument("--strikes", type=int, default=3)
    ap.add_argument("--max-restarts", type=int, default=20)
    ap.add_argument("--out", type=Path, default=None, help="append the command's output here")
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    cmd = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
    restarts = 0
    pid, proc = a.adopt, None
    while True:
        if pid is None:
            fh = a.out.open("a", encoding="utf-8") if a.out else None
            proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT if fh else None)
            pid = proc.pid
            log({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "started_pid": pid, "cmd": cmd})
        how = watch(pid, a.every, a.strikes)
        code = proc.wait() if proc is not None else 0
        if how == "done" and code == 0:
            log({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "finished_pid": pid})
            return
        restarts += 1
        if restarts > a.max_restarts:
            log({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "gave_up": True})
            return
        while not healthy_and_cool(s := sample()):  # cool down before restarting
            s["waiting_to_restart"] = True
            log(s)
            time.sleep(a.every)
        pid, proc = None, None


if __name__ == "__main__":
    main()
