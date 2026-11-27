"""HTTP API + static web UI.

    uvicorn nexora.api.app:app --port 8000
"""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
import psycopg_pool
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from nexora.agent.actions import ActionService, ActionStore
from nexora.agent.llm import AnthropicLLM
from nexora.agent.loop import Agent
from nexora.agent.mcp_client import ToolGateway
from nexora.api.auth import authenticate, current_user, issue_token
from nexora.config import settings
from nexora.db.postgres import make_pool
from nexora.mcp_server.common import jsonable
from nexora.memory.session import SessionStore
from nexora.memory.user_memory import UserMemoryStore

log = logging.getLogger("nexora.api")
WEB = Path(__file__).resolve().parents[1] / "web"


class Login(BaseModel):
    username: str
    password: str


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


@dataclass
class Services:
    pool: object
    sessions: SessionStore
    memories: UserMemoryStore
    actions: ActionStore
    gateway: ToolGateway
    action_service: ActionService
    llm: object = None
    agent: Agent | None = None
    locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    tasks: set = field(default_factory=set)  # strong refs so in-flight turns survive client disconnects
    _agent_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def get_agent(self) -> Agent:
        async with self._agent_lock:
            if self.agent is None:
                tools = await self.gateway.list_tools()  # stable, sorted tool list -> cacheable prompt prefix
                self.agent = Agent(self.llm or AnthropicLLM(), self.gateway, tools, self.sessions, self.memories, self.actions)
            return self.agent


def build_services(pool=None, gateway=None, llm=None) -> Services:
    s = settings()
    pool = pool or make_pool()
    sessions, memories, actions = SessionStore(pool), UserMemoryStore(pool), ActionStore(pool)
    gateway = gateway or ToolGateway(s.mcp_url, timeout_s=s.tool_timeout_s, retries=s.tool_retries)
    return Services(pool, sessions, memories, actions, gateway, ActionService(actions, sessions, gateway), llm=llm)


def create_app(services: Services | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        svc = services or build_services()
        await svc.pool.open(wait=False)
        app.state.svc = svc
        yield
        await svc.pool.close()

    app = FastAPI(title="Nexora Assistant", lifespan=lifespan)
    svc = lambda: app.state.svc  # noqa: E731

    @app.exception_handler(TimeoutError)
    @app.exception_handler(psycopg.OperationalError)
    @app.exception_handler(psycopg_pool.PoolTimeout)
    async def database_unavailable(_request: Request, exc: Exception):
        log.warning("database unavailable: %s", type(exc).__name__)
        return JSONResponse({"detail": "The database is temporarily unavailable. Please retry shortly."}, status_code=503)

    async def owned_session(user: dict, session_id: str) -> dict:
        session = await svc().sessions.get(user["user_id"], session_id)
        if session is None:  # also for other users' sessions: indistinguishable from non-existent
            raise HTTPException(status_code=404, detail="session not found")
        return session

    @app.post("/api/login")
    async def login(body: Login):
        user = await authenticate(svc().pool, body.username, body.password)
        if not user:
            raise HTTPException(status_code=401, detail="invalid credentials")
        return {"token": issue_token(user), "user": user}

    @app.get("/api/me")
    async def me(user: dict = Depends(current_user)):
        return user

    @app.get("/api/sessions")
    async def list_sessions(user: dict = Depends(current_user)):
        return jsonable(await svc().sessions.list(user["user_id"]))

    @app.post("/api/sessions", status_code=201)
    async def create_session(user: dict = Depends(current_user)):
        return jsonable(await svc().sessions.create(user["user_id"]))

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str, user: dict = Depends(current_user)):
        session = await owned_session(user, session_id)
        messages = await svc().sessions.messages(user["user_id"], session_id)
        actions = await svc().actions.for_session(user["user_id"], session["session_id"])
        return jsonable({"session": {k: session[k] for k in ("session_id", "title", "summary", "created_at", "updated_at")},
                         "messages": messages, "actions": actions})

    @app.delete("/api/sessions/{session_id}", status_code=204)
    async def delete_session(session_id: str, user: dict = Depends(current_user)):
        if not await svc().sessions.delete(user["user_id"], session_id):
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/api/sessions/{session_id}/chat")
    async def chat(session_id: str, body: ChatIn, user: dict = Depends(current_user)):
        session = await owned_session(user, session_id)
        try:
            agent = await svc().get_agent()
        except Exception:
            log.exception("could not load tool definitions")
            raise HTTPException(status_code=503, detail="The tool server is unavailable; cannot answer without it.")
        queue: asyncio.Queue = asyncio.Queue()
        lock = svc().locks.setdefault(str(session["session_id"]), asyncio.Lock())

        async def emit(event: dict) -> None:
            await queue.put(event)

        async def run() -> None:
            async with lock:  # one turn at a time per session keeps turn numbering consistent
                fresh = await svc().sessions.get(user["user_id"], session_id)
                try:
                    await agent.run_turn(user, fresh, body.message, emit)
                except Exception:
                    log.exception("turn failed")
                    await queue.put({"type": "error", "message": "The assistant hit an internal error while answering. Please retry."})
            await queue.put(None)

        task = asyncio.create_task(run())
        svc().tasks.add(task)
        task.add_done_callback(svc().tasks.discard)

        async def stream():
            while (event := await queue.get()) is not None:
                yield f"data: {json.dumps(jsonable(event), default=str)}\n\n"
            await task

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.get("/api/memories")
    async def list_memories(user: dict = Depends(current_user)):
        return jsonable(await svc().memories.list(user["user_id"]))

    @app.delete("/api/memories/{memory_id}", status_code=204)
    async def delete_memory(memory_id: int, user: dict = Depends(current_user)):
        if not await svc().memories.delete(user["user_id"], memory_id):
            raise HTTPException(status_code=404, detail="memory not found")

    async def decide(action_id: str, user: dict, confirm: bool):
        try:
            return jsonable(await svc().action_service.decide(user, action_id, confirm))
        except LookupError:
            raise HTTPException(status_code=404, detail="action not found")
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e))

    @app.post("/api/actions/{action_id}/confirm")
    async def confirm_action(action_id: str, user: dict = Depends(current_user)):
        return await decide(action_id, user, True)

    @app.post("/api/actions/{action_id}/cancel")
    async def cancel_action(action_id: str, user: dict = Depends(current_user)):
        return await decide(action_id, user, False)

    @app.get("/api/health")
    async def health():
        status = {"postgres": "ok", "mcp": "ok"}
        try:
            async with asyncio.timeout(3):
                async with svc().pool.connection() as conn:
                    await conn.execute("SELECT 1")
        except Exception:
            status["postgres"] = "unavailable"
        if svc().gateway.breaker.is_open():
            status["mcp"] = "circuit_open"
        return JSONResponse(status, status_code=200 if status["postgres"] == "ok" else 503)

    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.get("/")
    async def index():
        return FileResponse(WEB / "index.html")

    return app


app = create_app()
