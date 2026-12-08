"""Use the submarine simulator as a tool inside a Pipecat voice pipeline.

The outer voice LLM passes the crew member's words to ``submarine_request`` and speaks the
returned reply. The simulator's own agent does the reasoning, tool use and authority gating.
"""
from __future__ import annotations

import os

import httpx

SIMULATOR_URL = os.getenv("SIMULATOR_URL", "http://127.0.0.1:8000")
FUNCTION_NAME = "submarine_request"

TOOL_DESCRIPTION = (
    "Send a spoken request from a crew member to DREADLITTLE, the ship's AI, which monitors and operates "
    "the submarine. Pass the crew member's words verbatim as 'request', without rephrasing or answering "
    "yourself. Then speak the returned 'reply' to the crew verbatim, without adding, summarising or "
    "changing anything."
)

OPENAI_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": FUNCTION_NAME,
        "description": TOOL_DESCRIPTION,
        "parameters": {
            "type": "object",
            "properties": {
                "request": {"type": "string", "description": "The crew member's words, verbatim."}
            },
            "required": ["request"],
        },
    },
}


async def submarine_request(request: str, base_url: str | None = None, timeout: float = 90) -> dict:
    url = (base_url or SIMULATOR_URL).rstrip("/") + "/api/message"
    try:
        async with httpx.AsyncClient(timeout=timeout) as http:
            resp = await http.post(url, json={"text": request})
            resp.raise_for_status()
            data = resp.json()
        return {"reply": data["reply"], "pending_confirmation": data.get("pending_confirmation")}
    except Exception as exc:
        return {"reply": "Ship's system is not responding.", "error": f"{type(exc).__name__}: {exc}"}


# --- Pipecat glue -------------------------------------------------------------------------------
# Checked against https://docs.pipecat.ai/guides/learn/function-calling (FunctionSchema,
# ToolsSchema, FunctionCallParams, params.arguments, params.result_callback,
# llm.register_function(name, handler)). Not executed here: pipecat is not installed.
# Pipecat is imported lazily so this module works without it.

def _pipecat_import(module: str, name: str):
    """Pipecat has moved its schema modules between releases; accept either location."""
    import importlib

    for base in ("pipecat.adapters.llm.schemas", "pipecat.adapters.schemas"):
        try:
            return getattr(importlib.import_module(f"{base}.{module}"), name)
        except (ImportError, AttributeError):
            continue
    raise ImportError(f"Could not import {name} from pipecat; check the installed pipecat version")


def pipecat_function_schema():
    FunctionSchema = _pipecat_import("function_schema", "FunctionSchema")

    return FunctionSchema(
        name=FUNCTION_NAME,
        description=TOOL_DESCRIPTION,
        properties={"request": {"type": "string", "description": "The crew member's words, verbatim."}},
        required=["request"],
    )


def pipecat_tools_schema():
    ToolsSchema = _pipecat_import("tools_schema", "ToolsSchema")

    return ToolsSchema(standard_tools=[pipecat_function_schema()])


async def handle_submarine_request(params, base_url: str | None = None) -> None:
    result = await submarine_request(str(params.arguments.get("request", "")), base_url=base_url)
    await params.result_callback(result)


def register(llm, base_url: str | None = None) -> None:
    async def handler(params):
        await handle_submarine_request(params, base_url=base_url)

    llm.register_function(FUNCTION_NAME, handler)
