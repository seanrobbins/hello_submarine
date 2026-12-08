from fastapi.testclient import TestClient

from hello_submarine.config import Settings
from hello_submarine.server import create_app


def make_client():
    settings = Settings(
        base_url="http://localhost/v1", model="m", api_key=None, llm_mode="fallback",
        llm_timeout_s=5, sim_speed=1, wait_speed=1000,
    )
    return TestClient(create_app(settings))


def test_health_fallback():
    with make_client() as c:
        body = c.get("/api/health").json()
        assert body["ok"] and body["mode"] == "fallback" and body["model"] is None


def test_galley_fire_flow():
    with make_client() as c:
        assert c.post("/api/casualty", json={"kind": "fire", "compartment": "galley"}).status_code == 200
        r = c.post("/api/message", json={"text": "Where is that smoke coming from?"}).json()
        assert "galley" in r["reply"].lower()
        state = c.get("/api/state").json()["state"]
        text = str(state)
        assert "galley" in text
        comps = state.get("compartments", state)
        galley = comps["galley"] if isinstance(comps, dict) else next(x for x in comps if x.get("id") == "galley" or x.get("name") == "galley")
        assert galley["fire"] == 0


def test_config_exposes_pipecat_url():
    with make_client() as c:
        assert c.get("/api/config").json() == {"pipecat_url": "http://127.0.0.1:7860"}


def test_bad_inputs():
    with make_client() as c:
        assert c.post("/api/casualty", json={"kind": "nope"}).status_code == 400
        assert c.post("/api/message", json={"text": "  "}).status_code == 400


def test_reset():
    with make_client() as c:
        c.post("/api/casualty", json={"kind": "fire", "compartment": "galley"})
        c.post("/api/message", json={"text": "Scram the reactor"})
        assert c.get("/api/state").json()["pending_confirmation"]
        assert c.post("/api/reset").json() == {"ok": True}
        st = c.get("/api/state").json()
        assert st["pending_confirmation"] is None
        st2 = c.get("/api/state").json()["state"]
        assert st2["alerts"] == []
        assert not st2["compartments"]["galley"]["flame_detector"]


def test_websocket_events():
    with make_client() as c:
        with c.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "hello"
            c.post("/api/message", json={"text": "Status report"})
            types = []
            for _ in range(200):
                msg = ws.receive_json()
                types.append(msg["type"])
                if msg["type"] == "reply":
                    break
            assert "reply" in types
            assert "tool_start" in types
