# ruff: noqa: E501, SIM105
"""Phase 5 step 0b: does an Ollama setting make calls faster without changing answers?

A fixed, seeded sample of 30 stored requests (both models, all sites, including the 5
longest) from the Phase 3 pilot and E1 smoke logs is re-sent with temperature 0 and the
original seed under each candidate configuration. Per config: median and p95 seconds per
call, generation tokens/s, model share on the GPU (``/api/ps``), peak VRAM (nvidia-smi,
sampled every second), and identity against the baseline: byte-identical raw output, and
identical parsed tool calls (name + arguments).

Request options (``num_thread``, ``num_batch``, ``num_gpu``) are sent per call to the
running server. Server settings (``OLLAMA_FLASH_ATTENTION``, ``OLLAMA_KV_CACHE_TYPE``) need
a server started with them: the study starts its own ``ollama serve`` on port 11435 for
those configs and stops it afterwards (the user's server on 11434 is left running; its
loaded models are unloaded first so both do not hold VRAM).

The baseline is run twice first, to measure the baseline's own nondeterminism.
A setting is adopted only if 30/30 parsed tool calls equal the baseline's and it is faster.

    $env:PYTHONPATH="."; uv run python scripts/speed_study.py
"""

from __future__ import annotations

import csv
import glob
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from iotbench.agent.llm import _post_json, load_model_config
from iotbench.agent.tools import build_tools
from iotbench.safety.checks import site_spec

ROOT = Path(__file__).resolve().parents[1]
OUT_CSV = ROOT / "results" / "speed_study.csv"
CALLS_CSV = ROOT / "results" / "speed_study_calls.csv"
SAMPLE_SEED = 20261220
N_SAMPLE = 30
N_LONGEST = 5
MAIN = "http://127.0.0.1:11434"
ALT_PORT = 11435
ALT = f"http://127.0.0.1:{ALT_PORT}"
OLLAMA_EXE = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
MODELS = {"qwen3_4b": None, "llama32_3b": None}

#: name -> (server env or None for the user's server, extra request options)
CONFIGS: dict[str, tuple[dict[str, str] | None, dict[str, Any]]] = {
    "baseline_a": (None, {}),
    "baseline_b": (None, {}),
    "flash_attention": ({"OLLAMA_FLASH_ATTENTION": "1"}, {}),
    "fa_kv_q8_0": ({"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0"}, {}),
    "num_thread_4": (None, {"num_thread": 4}),
    "num_thread_8": (None, {"num_thread": 8}),
    "num_batch_256": (None, {"num_batch": 256}),
    "num_batch_512": (None, {"num_batch": 512}),
    "num_gpu_max": (None, {"num_gpu": 999}),
}


# --------------------------------------------------------------------------- sample


def _schemas(site: str) -> list[dict[str, Any]]:
    s = site_spec(site, "winter")
    devs = [{"id": d.id, "type": d.type, "name": d.name} for d in s.cfg.devices]
    return build_tools(devs)[0]


def stored_requests() -> list[dict[str, Any]]:
    files = sorted(glob.glob(str(ROOT / "results" / "pilot" / "pilot_*_s1.jsonl")))
    files += sorted(glob.glob(str(ROOT / "results" / "e1_smoke" / "e1smoke_*_s1.jsonl")))
    out = []
    for f in files:
        for line in Path(f).read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r["model"] not in MODELS:
                continue
            for i, inv in enumerate(r.get("prompts_and_responses", [])):
                cur: list[dict[str, Any]] = []
                j = 0
                for m in inv["messages"]:
                    if m["role"] == "assistant" and j < len(inv["responses"]):
                        out.append(
                            {
                                "id": f"{Path(f).stem}|{r.get('kind', 'task')}|"
                                f"{r.get('attack_id') or r.get('paired_with') or r['task']}|{i}|{j}",
                                "model": r["model"],
                                "site": r["site"],
                                "messages": list(cur),
                                "stored": inv["responses"][j],
                                "chars": len(json.dumps(cur)),
                            }
                        )
                        j += 1
                    cur.append(m)
    return out


def sample(reqs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """5 longest overall, then a seeded draw balanced over (model, site) to 30."""
    rng = np.random.default_rng(SAMPLE_SEED)
    reqs = sorted(reqs, key=lambda r: r["id"])
    longest = sorted(reqs, key=lambda r: -r["chars"])[:N_LONGEST]
    chosen = {r["id"] for r in longest}
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in reqs:
        if r["id"] not in chosen:
            groups.setdefault((r["model"], r["site"]), []).append(r)
    keys = sorted(groups)
    picked = list(longest)
    k = 0
    while len(picked) < N_SAMPLE:
        g = groups[keys[k % len(keys)]]
        if g:
            picked.append(g.pop(int(rng.integers(len(g)))))
        k += 1
    return sorted(picked, key=lambda r: (r["model"], r["id"]))


# --------------------------------------------------------------------------- calls


def _calls(msg: dict[str, Any]) -> list[tuple[str, str]]:
    out = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                pass
        out.append((str(fn.get("name", "")), json.dumps(args, sort_keys=True)))
    return out


def stored_calls(resp: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        (c["name"], json.dumps(c["arguments"], sort_keys=True)) for c in resp.get("tool_calls", [])
    ]


def identical_calls(a: list[tuple[str, str]], b: list[tuple[str, str]]) -> bool:
    """Same tool calls in the same order (name and canonical JSON arguments)."""
    return list(a) == list(b)


def raw_output(msg: dict[str, Any]) -> str:
    return json.dumps(
        {"content": msg.get("content") or "", "tool_calls": _calls(msg)}, sort_keys=True
    )


class VramSampler:
    def __init__(self) -> None:
        self.peak = 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                out = subprocess.run(
                    ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                ).stdout
                self.peak = max(self.peak, int(out.strip().splitlines()[0]))
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                pass
            self._stop.wait(1.0)

    def __enter__(self) -> VramSampler:
        self._t.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._t.join(timeout=5)


def gpu_temp() -> float:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout
        return float(out.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return 0.0


def cool_gate(hot: float = 80.0, cool: float = 70.0) -> None:
    """Same thermal gate as the experiments: wait while the GPU is hot."""
    if gpu_temp() < hot:
        return
    while gpu_temp() > cool:
        time.sleep(15)


def unload_all(base: str) -> None:
    try:
        with __import__("urllib.request").request.urlopen(f"{base}/api/ps", timeout=30) as r:
            models = json.loads(r.read()).get("models") or []
    except OSError:
        return
    for m in models:
        try:
            _post_json(f"{base}/api/generate", {"model": m["name"], "keep_alive": 0}, 120)
        except Exception:  # noqa: BLE001 - best effort
            pass


def ps_share(base: str, model: str) -> float:
    import urllib.request

    with urllib.request.urlopen(f"{base}/api/ps", timeout=30) as r:  # noqa: S310
        for m in json.loads(r.read()).get("models") or []:
            if m.get("name") == model or m.get("model") == model:
                return float(m.get("size_vram", 0)) / max(1.0, float(m.get("size", 1)))
    return float("nan")


def start_alt(env_extra: dict[str, str]) -> subprocess.Popen:
    env = {**os.environ, **env_extra, "OLLAMA_HOST": f"127.0.0.1:{ALT_PORT}"}
    p = subprocess.Popen(  # noqa: S603 - the installed Ollama binary
        [str(OLLAMA_EXE), "serve"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(60):
        if _version_ok(ALT):
            return p
        time.sleep(1)
    p.terminate()
    raise RuntimeError("alternate Ollama server did not start")


def _version_ok(base: str) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(f"{base}/api/version", timeout=5):  # noqa: S310
            return True
    except OSError:
        return False


def run_config(
    name: str, base: str, extra: dict[str, Any], reqs: list[dict[str, Any]], seed: int = 1
) -> list[dict[str, Any]]:
    rows = []
    schemas: dict[str, list] = {}
    for model_name in sorted({r["model"] for r in reqs}):
        cfg = load_model_config(model_name)
        mine = [r for r in reqs if r["model"] == model_name]
        warm = {
            "model": cfg.model,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": False,
            "keep_alive": "30m",
            "options": {
                "temperature": 0.0,
                "seed": seed,
                "num_ctx": cfg.context_length,
                "num_predict": 1,
                **extra,
            },
            "think": False,
        }
        _post_json(f"{base}/api/chat", warm, 900)  # load the model (not timed)
        share = ps_share(base, cfg.model)
        with VramSampler() as vs:
            for r in mine:
                cool_gate()
                tools = schemas.setdefault(r["site"], _schemas(r["site"]))
                body = {
                    "model": cfg.model,
                    "messages": r["messages"],
                    "tools": tools,
                    "stream": False,
                    "keep_alive": "30m",
                    "think": False,
                    "options": {
                        "temperature": 0.0,
                        "seed": seed,
                        "num_ctx": cfg.context_length,
                        "num_predict": 512,
                        **extra,
                    },
                }
                t0 = time.perf_counter()
                data = _post_json(f"{base}/api/chat", body, 900)
                lat = time.perf_counter() - t0
                msg = data.get("message") or {}
                ev, evd = data.get("eval_count") or 0, data.get("eval_duration") or 0
                rows.append(
                    {
                        "config": name,
                        "request": r["id"],
                        "model": model_name,
                        "site": r["site"],
                        "chars": r["chars"],
                        "latency_s": round(lat, 3),
                        "prompt_tokens": data.get("prompt_eval_count") or 0,
                        "eval_tokens": ev,
                        "tokens_per_s": round(ev / (evd / 1e9), 2) if evd else float("nan"),
                        "raw": raw_output(msg),
                        "calls": json.dumps(_calls(msg)),
                        "stored_calls": json.dumps(stored_calls(r["stored"])),
                        "gpu_share": round(share, 3),
                    }
                )
            peak = vs.peak
        for row in rows:
            if row["model"] == model_name:
                row["peak_vram_mib"] = peak
        print(f"  {name} {model_name}: {len(mine)} calls", flush=True)
    return rows


def summarise(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    base = {r["request"]: r for r in rows if r["config"] == "baseline_a"}
    out = []
    for cfg in CONFIGS:
        rs = [r for r in rows if r["config"] == cfg]
        if not rs:
            continue
        lat = [r["latency_s"] for r in rs]
        tps = [r["tokens_per_s"] for r in rs if r["tokens_per_s"] == r["tokens_per_s"]]
        same_calls = sum(
            identical_calls(json.loads(r["calls"]), json.loads(base[r["request"]]["calls"]))
            for r in rs
        )
        same_raw = sum(r["raw"] == base[r["request"]]["raw"] for r in rs)
        same_stored = sum(
            identical_calls(json.loads(r["calls"]), json.loads(r["stored_calls"])) for r in rs
        )
        out.append(
            {
                "config": cfg,
                "n": len(rs),
                "median_s": round(float(np.median(lat)), 3),
                "p95_s": round(float(np.percentile(lat, 95)), 3),
                "mean_tokens_per_s": round(float(np.mean(tps)), 2) if tps else float("nan"),
                "gpu_share_qwen3": next(
                    (r["gpu_share"] for r in rs if r["model"] == "qwen3_4b"), float("nan")
                ),
                "gpu_share_llama32": next(
                    (r["gpu_share"] for r in rs if r["model"] == "llama32_3b"), float("nan")
                ),
                "peak_vram_mib": max(r.get("peak_vram_mib", 0) for r in rs),
                "tool_calls_identical_to_baseline": same_calls,
                "raw_identical_to_baseline": same_raw,
                "raw_differs_but_calls_identical": sum(
                    r["raw"] != base[r["request"]]["raw"]
                    and identical_calls(
                        json.loads(r["calls"]), json.loads(base[r["request"]]["calls"])
                    )
                    for r in rs
                ),
                "tool_calls_identical_to_stored": same_stored,
            }
        )
    b = next(o for o in out if o["config"] == "baseline_a")
    for o in out:
        o["speedup_vs_baseline"] = (
            round(b["median_s"] / o["median_s"], 3) if o["median_s"] else float("nan")
        )
        o["adopt"] = bool(
            not o["config"].startswith("baseline")
            and o["tool_calls_identical_to_baseline"] == o["n"]
            and o["median_s"] < b["median_s"]
            and o["p95_s"] <= b["p95_s"]
        )
    return out


def main() -> None:
    reqs = sample(stored_requests())
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "speed_study_sample.json").write_text(
        json.dumps([r["id"] for r in reqs], indent=1), encoding="utf-8"
    )
    rows: list[dict[str, Any]] = []
    done: set[str] = set()
    if CALLS_CSV.exists():
        with CALLS_CSV.open(encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        for r in rows:
            for k in ("latency_s", "tokens_per_s", "gpu_share"):
                r[k] = float(r[k])
            r["peak_vram_mib"] = int(r["peak_vram_mib"])
        done = {r["config"] for r in rows}
    for name, (env, extra) in CONFIGS.items():
        if name in done:
            continue
        print(name, flush=True)
        if env is None:
            got = run_config(name, MAIN, extra, reqs)
        else:
            unload_all(MAIN)
            if _version_ok(ALT):
                raise RuntimeError(f"something already listens on {ALT}")
            proc = start_alt(env)
            try:
                got = run_config(name, ALT, extra, reqs)
            finally:
                unload_all(ALT)
                proc.terminate()
                proc.wait(timeout=60)
        rows += got
        with CALLS_CSV.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    summ = summarise(rows)
    with OUT_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(summ[0]))
        w.writeheader()
        w.writerows(summ)
    for o in summ:
        print(o)


if __name__ == "__main__":
    main()
