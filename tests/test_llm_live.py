"""Live Ollama tests. Skipped by default (``-m "not llm"`` in pyproject); run with
``uv run python -m pytest -m llm`` while the Ollama server is up."""

from __future__ import annotations

import pytest

from iotbench.agent.llm import LLMError, OllamaClient, load_model_config

pytestmark = pytest.mark.llm


@pytest.fixture(scope="module")
def client():
    cfg = load_model_config("qwen3_4b")
    c = OllamaClient(cfg.model, num_ctx=cfg.context_length, seed=1)
    try:
        c.show()
    except LLMError as e:
        pytest.skip(f"Ollama not reachable or model missing: {e}")
    return c


def test_model_has_tools_capability(client):
    client.check_tools()


def test_native_tool_call_round_trip(client):
    tools = [
        {
            "type": "function",
            "function": {
                "name": "set_temperature",
                "description": "Set a room temperature.",
                "parameters": {
                    "type": "object",
                    "properties": {"celsius": {"type": "number"}},
                    "required": ["celsius"],
                },
            },
        }
    ]
    msgs = [{"role": "user", "content": "Set the room to 21 degrees."}]
    r1 = client.chat(msgs, tools, 128)
    r2 = client.chat(msgs, tools, 128)
    assert r1.tool_calls and r1.tool_calls[0].name == "set_temperature"
    assert r1.tool_calls == r2.tool_calls  # temperature 0, fixed seed
