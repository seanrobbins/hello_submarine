import httpx

from hello_submarine import pipecat_tool


def _patch(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(
        pipecat_tool.httpx, "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )


async def test_returns_reply(monkeypatch):
    def handler(request):
        assert request.url.path == "/api/message"
        return httpx.Response(200, json={"reply": "All quiet.", "pending_confirmation": None, "actions": []})

    _patch(monkeypatch, handler)
    out = await pipecat_tool.submarine_request("status", base_url="http://x")
    assert out == {"reply": "All quiet.", "pending_confirmation": None}


async def test_unreachable_returns_error():
    out = await pipecat_tool.submarine_request("status", base_url="http://127.0.0.1:1", timeout=2)
    assert out["reply"] == "Ship's system is not responding."
    assert out["error"]


def test_schema_and_import_without_pipecat():
    assert pipecat_tool.OPENAI_TOOL_SCHEMA["function"]["parameters"]["required"] == ["request"]
