"""FastAPI server: shared simulation, agent, event bus, REST API and websocket feed."""
from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .agent.agent import SubmarineAgent
from .agent.tools import ToolBox
from .config import Settings, load_settings
from .events import EventBus
from .sim import CASUALTIES, SubmarineState, inject

TICK_REAL_S = 0.25
STATE_EVERY_S = 0.5
ADVANCE_SLICES = 10
WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def create_app(settings: Settings | None = None, client=None) -> FastAPI:
    settings = settings or load_settings()
    if client is None and settings.llm_enabled:
        import openai

        client = openai.AsyncOpenAI(
            base_url=settings.base_url, api_key=settings.api_key, timeout=settings.llm_timeout_s
        )

    bus = EventBus()
    flags = {"advancing": False}

    def publish_state() -> None:
        bus.publish({"type": "state", "state": toolbox.state.snapshot()})

    async def advance(seconds: float) -> list[dict]:
        real_total = max(seconds / max(settings.wait_speed, 1e-6), 0.0)
        dt = seconds / ADVANCE_SLICES
        collected: list[dict] = []
        flags["advancing"] = True
        try:
            for _ in range(ADVANCE_SLICES):
                events = toolbox.state.tick(dt)
                for ev in events:
                    bus.publish({**ev, "type": "sim_event", "event": ev["type"]})
                collected.extend(events)
                publish_state()
                await asyncio.sleep(real_total / ADVANCE_SLICES)
        finally:
            flags["advancing"] = False
        return collected

    toolbox = ToolBox(SubmarineState(), emit=bus.publish, advance=advance, hold_timeout_s=settings.hold_timeout_s)
    agent = SubmarineAgent(toolbox, client, model=settings.model, timeout_s=settings.llm_timeout_s)

    def pending_summary():
        return toolbox.pending.summary if toolbox.pending else None

    async def ticker() -> None:
        since_state = 0.0
        while True:
            await asyncio.sleep(TICK_REAL_S)
            toolbox.expire_pending()
            if flags["advancing"]:
                continue
            for ev in toolbox.state.tick(TICK_REAL_S * settings.sim_speed):
                bus.publish({**ev, "type": "sim_event", "event": ev["type"]})
            since_state += TICK_REAL_S
            if since_state >= STATE_EVERY_S:
                since_state = 0.0
                publish_state()

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = asyncio.create_task(ticker())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="DREADLITTLE ship's AI simulator", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

    @app.post("/api/message")
    async def post_message(body: dict):
        text = str(body.get("text") or "").strip()
        if not text:
            raise HTTPException(400, "text is required")
        return await agent.handle(text)

    @app.post("/api/casualty")
    async def post_casualty(body: dict):
        try:
            event = inject(toolbox.state, str(body.get("kind") or ""), body.get("compartment"))
        except (ValueError, KeyError) as exc:
            raise HTTPException(400, str(exc.args[0]) if exc.args else str(exc))
        bus.publish({"type": "casualty", **event})
        publish_state()
        return event

    @app.get("/api/casualties")
    async def get_casualties():
        return CASUALTIES

    @app.post("/api/reset")
    async def reset():
        toolbox.state = SubmarineState()
        toolbox.pending = toolbox.lapsed = None
        toolbox.log.clear()
        toolbox.announcements.clear()
        agent.reset()
        bus.publish({"type": "reset"})
        publish_state()
        return {"ok": True}

    @app.get("/api/state")
    async def get_state():
        return {"state": toolbox.state.snapshot(), "mode": agent.mode, "pending_confirmation": pending_summary()}

    @app.get("/api/health")
    async def health():
        return {"ok": True, "mode": agent.mode, "model": settings.model if settings.llm_enabled else None}

    @app.get("/api/config")
    async def config():
        """Settings the browser needs. The chat connects to Pipecat directly over WebRTC."""
        return {"pipecat_url": settings.pipecat_url.rstrip("/")}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        queue = bus.subscribe()

        async def drain_incoming() -> None:
            while True:
                await websocket.receive_text()

        reader = asyncio.create_task(drain_incoming())
        try:
            await websocket.send_json(
                {
                    "type": "hello",
                    "mode": agent.mode,
                    "state": toolbox.state.snapshot(),
                    "pending_confirmation": pending_summary(),
                }
            )
            while True:
                getter = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({getter, reader}, return_when=asyncio.FIRST_COMPLETED)
                if getter not in done:
                    getter.cancel()
                    break
                await websocket.send_json(getter.result())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            reader.cancel()
            bus.unsubscribe(queue)

    if WEB_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

    return app


app = create_app()
