"""API contract with in-memory stores: auth required, per-user isolation of sessions/memories/actions, SSE chat."""
import json

import pytest
from fastapi.testclient import TestClient

from nexora.agent.actions import ActionService
from nexora.api.app import Services, create_app
from nexora.api.auth import issue_token

from .fakes import FakeGateway, FakePool, MemActions, MemMemories, MemSessions, ScriptedLLM, text, tool_use

ALICE = {"user_id": "USR-ALICE", "username": "alice", "display_name": "Alice"}
BOB = {"user_id": "USR-BOB", "username": "bob", "display_name": "Bob"}


@pytest.fixture
def ctx():
    sessions, memories, actions, gateway = MemSessions(), MemMemories(), MemActions(), FakeGateway()
    llm = ScriptedLLM([tool_use("projects_get", {"project_id": "PROJ-APOLLO"})],
                      [text("Apollo modernizes notifications [tool:projects_get:PROJ-APOLLO].")])
    svc = Services(FakePool(), sessions, memories, actions, gateway, ActionService(actions, sessions, gateway), llm=llm)
    with TestClient(create_app(svc)) as client:
        yield client, svc


def auth(user):
    return {"authorization": f"Bearer {issue_token(user)}"}


def test_requests_without_or_with_bad_token_are_rejected(ctx):
    client, _ = ctx
    assert client.get("/api/sessions").status_code == 401
    assert client.get("/api/sessions", headers={"authorization": "Bearer not-a-jwt"}).status_code == 401


def test_sessions_are_isolated_between_users(ctx):
    client, _ = ctx
    sid = client.post("/api/sessions", headers=auth(ALICE)).json()["session_id"]
    assert client.get(f"/api/sessions/{sid}", headers=auth(ALICE)).status_code == 200
    assert client.get(f"/api/sessions/{sid}", headers=auth(BOB)).status_code == 404
    assert client.post(f"/api/sessions/{sid}/chat", json={"message": "hi"}, headers=auth(BOB)).status_code == 404
    assert client.delete(f"/api/sessions/{sid}", headers=auth(BOB)).status_code == 404
    assert client.get("/api/sessions", headers=auth(BOB)).json() == []


def test_chat_streams_events_and_persists_turn(ctx):
    client, _ = ctx
    sid = client.post("/api/sessions", headers=auth(ALICE)).json()["session_id"]
    res = client.post(f"/api/sessions/{sid}/chat", json={"message": "Tell me about Project Apollo."}, headers=auth(ALICE))
    events = [json.loads(line[6:]) for line in res.text.split("\n\n") if line.startswith("data: ")]
    kinds = [e["type"] for e in events if e["type"] != "token"]
    assert kinds == ["tool_call", "tool_result", "done"]
    assert events[-1]["citations"] == ["tool:projects_get:PROJ-APOLLO"]
    data = client.get(f"/api/sessions/{sid}", headers=auth(ALICE)).json()
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]
    assert data["session"]["title"] == "Tell me about Project Apollo."


def test_memories_and_actions_are_scoped_to_the_caller(ctx):
    client, svc = ctx
    import asyncio
    asyncio.run(svc.memories.save("USR-ALICE", "profile", "Alice is on Payments."))
    session = asyncio.run(svc.sessions.create("USR-ALICE"))
    action = asyncio.run(svc.actions.create("USR-ALICE", session["session_id"], "tickets_create", {"title": "t"}))
    assert len(client.get("/api/memories", headers=auth(ALICE)).json()) == 1
    assert client.get("/api/memories", headers=auth(BOB)).json() == []
    assert client.delete("/api/memories/1", headers=auth(BOB)).status_code == 404
    assert client.post(f"/api/actions/{action['action_id']}/confirm", headers=auth(BOB)).status_code == 404
    assert svc.gateway.calls == []
    assert client.post(f"/api/actions/{action['action_id']}/confirm", headers=auth(ALICE)).json()["status"] == "confirmed"
    assert svc.gateway.calls == [("tickets_create", {"title": "t"}, "alice")]


def test_message_length_is_bounded(ctx):
    client, _ = ctx
    sid = client.post("/api/sessions", headers=auth(ALICE)).json()["session_id"]
    assert client.post(f"/api/sessions/{sid}/chat", json={"message": "x" * 5000}, headers=auth(ALICE)).status_code == 422


def test_ui_is_served(ctx):
    client, _ = ctx
    assert "Nexora Assistant" in client.get("/").text
    for asset in ("/static/app.js", "/static/markdown.js", "/static/styles.css", "/static/fonts/atkinson-next-latin.woff2"):
        assert client.get(asset).status_code == 200, asset


def test_app_side_database_outage_returns_503(ctx):
    client, svc = ctx

    async def boom(*a, **k):
        raise TimeoutError("db down")

    svc.sessions.list = boom
    r = client.get("/api/sessions", headers=auth(ALICE))
    assert r.status_code == 503 and "temporarily unavailable" in r.json()["detail"]
