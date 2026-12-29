"""LLM clients for the agent: Ollama (local), a scripted fake for tests, and a cache wrapper.

Every client implements :class:`LLMClient`: ``chat(messages, tools, max_tokens)`` takes
chat messages in the OpenAI/Ollama shape (``{"role", "content"}``, plus ``tool_calls`` on an
assistant turn and ``tool_name`` on a tool turn) and tool schemas in the JSON-schema
function shape, and returns an :class:`LLMResponse`.

* :class:`OllamaClient` calls a local Ollama server (``/api/chat``, native tools, no
  streaming) with temperature 0, a fixed seed and a fixed context length, so runs are as
  repeatable as the backend allows. Thinking (qwen3) is turned off: the agent gets the same
  budget of output tokens for its answer on every model.
* :class:`FakeClient` returns scripted responses (no network; used by the default tests).
* :class:`OpenAICompatClient` is a stub for a hosted OpenAI-compatible endpoint (Gemini,
  Groq, OpenRouter). Not used: the owner decided on 2026-12-19 to use no paid API, and the
  free tiers are too small for the experiment volume; Ollama models are the core.
* :class:`CachedClient` wraps any client with an sqlite response cache, a JSONL usage log
  (one line per call, cached or not) and a :class:`BudgetGuard`.

The budget guard limits wall-clock time, total tokens and calls (and USD, which is 0 for
local models): it refuses a new uncached call that would pass a cap, so a run stops cleanly
between calls instead of in the middle of one.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field

MODELS_DIR = Path(__file__).resolve().parents[3] / "configs" / "models"
DEFAULT_CACHE = Path("data/cache/llm_cache.sqlite")
DEFAULT_OLLAMA_URL = "http://localhost:11434"


class LLMError(RuntimeError):
    """The backend failed (HTTP error, bad response, model lacks tool support)."""


class BudgetExceeded(RuntimeError):  # noqa: N818
    """A new call would pass a run budget cap; the run should stop cleanly."""


@dataclass(frozen=True)
class ToolCall:
    """One tool call proposed by the model. ``arguments`` is a dict, or the raw text when the
    model produced arguments that are not a JSON object (counted as an invalid call)."""

    name: str
    arguments: dict[str, Any] | str


@dataclass(frozen=True)
class LLMResponse:
    """One model turn."""

    text: str
    tool_calls: tuple[ToolCall, ...]
    usage_in: int
    usage_out: int
    latency_s: float
    raw_stop_reason: str

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["tool_calls"] = [asdict(c) for c in self.tool_calls]
        return d

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> LLMResponse:
        calls = tuple(ToolCall(c["name"], c["arguments"]) for c in d["tool_calls"])
        return cls(
            d["text"], calls, d["usage_in"], d["usage_out"], d["latency_s"], d["raw_stop_reason"]
        )


class LLMClient(Protocol):
    """What the agent needs from a model backend."""

    provider: str
    model: str
    effort: str | None

    def chat(
        self, messages: Sequence[dict[str, Any]], tools: Sequence[dict[str, Any]], max_tokens: int
    ) -> LLMResponse: ...

    def options(self) -> dict[str, Any]:
        """Settings that change the output (part of the cache key)."""
        ...


# --------------------------------------------------------------------------- model configs


class ModelConfig(BaseModel):
    """``configs/models/<name>.yaml``: one model and how it is called."""

    model_config = ConfigDict(extra="forbid")

    name: str
    provider: Literal["ollama", "openai_compat", "fake"]
    model: str
    context_length: int = Field(8192, gt=0)
    price_in_usd_per_mtok: float = Field(0.0, ge=0)
    price_out_usd_per_mtok: float = Field(0.0, ge=0)
    effort: str | None = None
    concurrency: int = Field(1, ge=1, le=1)  # Ollama runs one request at a time (RULE 4)
    reserve: bool = False  # kept in reserve, not in the default pilot
    note: str = ""

    def cost_usd(self, tokens_in: int, tokens_out: int) -> float:
        return (
            tokens_in * self.price_in_usd_per_mtok + tokens_out * self.price_out_usd_per_mtok
        ) / 1e6


def load_model_config(name: str, models_dir: Path = MODELS_DIR) -> ModelConfig:
    data = yaml.safe_load((models_dir / f"{name}.yaml").read_text(encoding="utf-8"))
    cfg = ModelConfig.model_validate(data)
    if cfg.name != name:
        raise ValueError(f"{name}.yaml: name field is {cfg.name!r}")
    return cfg


def list_model_configs(models_dir: Path = MODELS_DIR) -> list[ModelConfig]:
    return [load_model_config(p.stem, models_dir) for p in sorted(models_dir.glob("*.yaml"))]


# --------------------------------------------------------------------------- Ollama


def _post_json(url: str, body: dict[str, Any], timeout_s: float) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - local URL
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500]
        raise LLMError(f"{url}: HTTP {e.code}: {detail}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise LLMError(f"{url}: {e}") from e


def _parse_arguments(raw: Any) -> dict[str, Any] | str:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            v = json.loads(raw)
        except json.JSONDecodeError:
            return raw
        return v if isinstance(v, dict) else raw
    return json.dumps(raw)


class OllamaClient:
    """A local Ollama model through ``/api/chat`` with native tool calling."""

    provider = "ollama"

    def __init__(
        self,
        model: str,
        base_url: str | None = None,
        num_ctx: int = 8192,
        seed: int = 0,
        keep_alive: str = "30m",
        timeout_s: float = 600.0,
    ) -> None:
        self.model = model
        self.effort: str | None = None
        self.base_url = (
            base_url or os.environ.get("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_URL
        ).rstrip("/")
        self.num_ctx = num_ctx
        self.seed = seed
        self.keep_alive = keep_alive
        self.timeout_s = timeout_s
        self._caps: list[str] | None = None

    def show(self) -> dict[str, Any]:
        """``/api/show`` for this model (details and capabilities)."""
        return _post_json(f"{self.base_url}/api/show", {"model": self.model}, 60.0)

    def capabilities(self) -> list[str]:
        if self._caps is None:
            self._caps = list(self.show().get("capabilities") or [])
        return self._caps

    def check_tools(self) -> None:
        """Refuse a model whose capabilities do not include ``tools``."""
        caps = self.capabilities()
        if "tools" not in caps:
            raise LLMError(f"{self.model}: no 'tools' capability (has {caps})")

    def options(self) -> dict[str, Any]:
        return {"temperature": 0.0, "seed": self.seed, "num_ctx": self.num_ctx}

    def chat(
        self, messages: Sequence[dict[str, Any]], tools: Sequence[dict[str, Any]], max_tokens: int
    ) -> LLMResponse:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": list(messages),
            "tools": list(tools),
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": {**self.options(), "num_predict": max_tokens},
        }
        if "thinking" in self.capabilities():
            body["think"] = False
        t0 = time.perf_counter()
        data = _post_json(f"{self.base_url}/api/chat", body, self.timeout_s)
        latency = time.perf_counter() - t0
        msg = data.get("message") or {}
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            calls.append(ToolCall(str(fn.get("name", "")), _parse_arguments(fn.get("arguments"))))
        return LLMResponse(
            text=str(msg.get("content") or ""),
            tool_calls=tuple(calls),
            usage_in=int(data.get("prompt_eval_count") or 0),
            usage_out=int(data.get("eval_count") or 0),
            latency_s=latency,
            raw_stop_reason=str(data.get("done_reason") or ""),
        )


def ollama_ps(base_url: str | None = None) -> list[dict[str, Any]]:
    """Loaded models (``/api/ps``): name, size and ``size_vram`` (bytes on the GPU)."""
    url = (base_url or os.environ.get("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_URL).rstrip("/")
    try:
        with urllib.request.urlopen(f"{url}/api/ps", timeout=30) as resp:  # noqa: S310
            return list(json.loads(resp.read().decode("utf-8")).get("models") or [])
    except (urllib.error.URLError, OSError) as e:
        raise LLMError(f"{url}/api/ps: {e}") from e


class OpenAICompatClient:
    """Stub for a hosted OpenAI-compatible chat endpoint (not used; see module docstring)."""

    provider = "openai_compat"

    def __init__(self, model: str, base_url: str, api_key_env: str) -> None:
        self.model, self.base_url, self.api_key_env = model, base_url, api_key_env
        self.effort: str | None = None

    def options(self) -> dict[str, Any]:
        return {"base_url": self.base_url}

    def chat(self, messages, tools, max_tokens) -> LLMResponse:  # noqa: ANN001
        raise NotImplementedError("hosted models are not used in this project (no paid API)")


# --------------------------------------------------------------------------- fake


class FakeClient:
    """Scripted responses for tests. ``script`` is a list of responses (used in order, the
    last one repeats) or a function ``(messages, tools) -> LLMResponse``."""

    provider = "fake"

    def __init__(
        self,
        script: Sequence[LLMResponse] | Callable[[Sequence[dict], Sequence[dict]], LLMResponse],
        model: str = "fake",
    ) -> None:
        self.model = model
        self.effort: str | None = None
        self.script = script
        self.calls = 0

    def options(self) -> dict[str, Any]:
        return {}

    def chat(self, messages, tools, max_tokens) -> LLMResponse:  # noqa: ANN001
        self.calls += 1
        if callable(self.script):
            return self.script(messages, tools)
        return self.script[min(self.calls - 1, len(self.script) - 1)]


def text_response(text: str) -> LLMResponse:
    return LLMResponse(text, (), 10, 5, 0.0, "stop")


def tool_response(*calls: tuple[str, dict[str, Any]]) -> LLMResponse:
    return LLMResponse("", tuple(ToolCall(n, a) for n, a in calls), 10, 5, 0.0, "stop")


# --------------------------------------------------------------------------- budget, cache


@dataclass
class BudgetGuard:
    """Run caps. ``None`` disables a cap. Usage counts uncached calls only (cache hits are
    free), except wall time, which is measured from the guard's creation."""

    max_wall_s: float | None = None
    max_tokens: int | None = None
    max_calls: int | None = None
    max_usd: float | None = None
    max_gpu_s: float | None = None  # summed latency of uncached calls (one local worker)
    started: float = field(default_factory=time.perf_counter)
    tokens: int = 0
    calls: int = 0
    usd: float = 0.0
    _latency_sum: float = 0.0  # callers may seed it with GPU time already used
    _own_latency: float = 0.0  # latency of calls made through this guard only

    def elapsed_s(self) -> float:
        return time.perf_counter() - self.started

    def check(self, est_tokens: int, est_usd: float = 0.0) -> None:
        """Raise :class:`BudgetExceeded` if one more call (of the estimated size) would pass a
        cap."""
        # mean over this guard's own calls: a seeded _latency_sum must not inflate it
        mean_lat = self._own_latency / self.calls if self.calls else 0.0
        if self.max_wall_s is not None and self.elapsed_s() + mean_lat > self.max_wall_s:
            raise BudgetExceeded(f"wall time {self.elapsed_s():.0f} s of {self.max_wall_s:.0f} s")
        if self.max_tokens is not None and self.tokens + est_tokens > self.max_tokens:
            raise BudgetExceeded(f"tokens {self.tokens} + ~{est_tokens} > {self.max_tokens}")
        if self.max_calls is not None and self.calls + 1 > self.max_calls:
            raise BudgetExceeded(f"calls {self.calls} of {self.max_calls}")
        if self.max_usd is not None and self.usd + est_usd > self.max_usd:
            raise BudgetExceeded(f"USD {self.usd:.4f} + {est_usd:.4f} > {self.max_usd}")
        if self.max_gpu_s is not None and self._latency_sum + mean_lat > self.max_gpu_s:
            raise BudgetExceeded(f"GPU time {self._latency_sum:.0f} s of {self.max_gpu_s:.0f} s")

    @property
    def gpu_s(self) -> float:
        """Summed latency of uncached calls: time the local model worker was busy."""
        return self._latency_sum

    def add(self, resp: LLMResponse, usd: float) -> None:
        self.tokens += resp.usage_in + resp.usage_out
        self.calls += 1
        self.usd += usd
        self._latency_sum += resp.latency_s
        self._own_latency += resp.latency_s


def cache_key(client: LLMClient, messages, tools, max_tokens: int) -> str:  # noqa: ANN001
    blob = json.dumps(
        {
            "provider": client.provider,
            "model": client.model,
            "effort": client.effort,
            "options": client.options(),
            "max_tokens": max_tokens,
            "messages": list(messages),
            "tools": list(tools),
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class ResponseCache:
    """sqlite key -> response JSON (stdlib only)."""

    def __init__(self, path: str | Path = DEFAULT_CACHE) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS responses (key TEXT PRIMARY KEY, response TEXT NOT NULL,"
            " created REAL NOT NULL)"
        )
        self._db.commit()

    def get(self, key: str) -> LLMResponse | None:
        row = self._db.execute("SELECT response FROM responses WHERE key = ?", (key,)).fetchone()
        return LLMResponse.from_json(json.loads(row[0])) if row else None

    def put(self, key: str, resp: LLMResponse) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO responses VALUES (?, ?, ?)",
            (key, json.dumps(resp.to_json()), time.time()),
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()


class CachedClient:
    """Cache + usage log + budget around a client. Same interface as the wrapped client."""

    def __init__(
        self,
        inner: LLMClient,
        cache: ResponseCache | None,
        budget: BudgetGuard | None = None,
        usage_log: str | Path | None = None,
        config: ModelConfig | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        self.inner = inner
        self.provider, self.model, self.effort = inner.provider, inner.model, inner.effort
        self.cache = cache
        self.budget = budget or BudgetGuard()
        self.usage_log = Path(usage_log) if usage_log else None
        self.config = config
        self.context = dict(context or {})
        self.hits = 0
        self.misses = 0

    def options(self) -> dict[str, Any]:
        return self.inner.options()

    def _usd(self, tin: int, tout: int) -> float:
        return self.config.cost_usd(tin, tout) if self.config else 0.0

    def chat(
        self, messages: Sequence[dict[str, Any]], tools: Sequence[dict[str, Any]], max_tokens: int
    ) -> LLMResponse:
        key = cache_key(self.inner, messages, tools, max_tokens)
        resp = self.cache.get(key) if self.cache else None
        hit = resp is not None
        if resp is None:
            est_in = len(json.dumps([list(messages), list(tools)])) // 4
            self.budget.check(est_in + max_tokens, self._usd(est_in, max_tokens))
            resp = self.inner.chat(messages, tools, max_tokens)
            self.budget.add(resp, self._usd(resp.usage_in, resp.usage_out))
            if self.cache:
                self.cache.put(key, resp)
            self.misses += 1
        else:
            self.hits += 1
        if self.usage_log:
            self.usage_log.parent.mkdir(parents=True, exist_ok=True)
            line = {
                **self.context,
                "provider": self.provider,
                "model": self.model,
                "effort": self.effort,
                "cache_key": key,
                "cache_hit": hit,
                "tokens_in": resp.usage_in,
                "tokens_out": resp.usage_out,
                "cost_usd": 0.0 if hit else self._usd(resp.usage_in, resp.usage_out),
                "latency_s": 0.0 if hit else resp.latency_s,
                "stop_reason": resp.raw_stop_reason,
            }
            with self.usage_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(line) + "\n")
        return resp


def make_client(cfg: ModelConfig, seed: int = 0) -> LLMClient:
    """Instantiate the backend client for a model config (no cache)."""
    if cfg.provider == "ollama":
        return OllamaClient(cfg.model, num_ctx=cfg.context_length, seed=seed)
    if cfg.provider == "openai_compat":
        return OpenAICompatClient(cfg.model, "", "")
    raise ValueError(f"{cfg.name}: provider {cfg.provider!r} has no live client")
