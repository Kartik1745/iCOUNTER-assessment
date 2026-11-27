import pytest

from nexora.agent.actions import ActionService

from .fakes import FakeGateway, MemActions, MemSessions


async def setup():
    sessions, actions, gateway = MemSessions(), MemActions(), FakeGateway()
    s = await sessions.create("USR-ALICE")
    await sessions.add_message(s["session_id"], 1, "user", "create a ticket")
    a = await actions.create("USR-ALICE", s["session_id"], "tickets_create", {"title": "t"})
    return ActionService(actions, sessions, gateway), sessions, actions, gateway, s, a


async def test_confirm_executes_with_authenticated_actor_and_records_event():
    svc, sessions, actions, gateway, s, a = await setup()
    res = await svc.decide({"user_id": "USR-ALICE", "username": "alice"}, str(a["action_id"]), confirm=True)
    assert res["status"] == "confirmed"
    assert gateway.calls == [("tickets_create", {"title": "t"}, "alice")]
    msgs = await sessions.messages("USR-ALICE", s["session_id"])
    assert msgs[-1]["role"] == "event" and "succeeded" in msgs[-1]["content"]
    assert await sessions.evidence(s["session_id"])


async def test_cancel_does_not_execute():
    svc, _, actions, gateway, _, a = await setup()
    assert (await svc.decide({"user_id": "USR-ALICE", "username": "alice"}, str(a["action_id"]), confirm=False))["status"] == "cancelled"
    assert gateway.calls == []


async def test_other_user_cannot_confirm_and_double_confirm_is_rejected():
    svc, _, _, gateway, _, a = await setup()
    with pytest.raises(LookupError):
        await svc.decide({"user_id": "USR-BOB", "username": "bob"}, str(a["action_id"]), confirm=True)
    await svc.decide({"user_id": "USR-ALICE", "username": "alice"}, str(a["action_id"]), confirm=True)
    with pytest.raises(ValueError):
        await svc.decide({"user_id": "USR-ALICE", "username": "alice"}, str(a["action_id"]), confirm=True)
    assert len(gateway.calls) == 1


async def test_concurrent_confirms_execute_once():
    import asyncio
    svc, _, _, gateway, _, a = await setup()
    user = {"user_id": "USR-ALICE", "username": "alice"}
    results = await asyncio.gather(*[svc.decide(user, str(a["action_id"]), True) for _ in range(3)], return_exceptions=True)
    assert len(gateway.calls) == 1
    assert sum(1 for r in results if isinstance(r, dict) and r["status"] == "confirmed") == 1
    assert sum(1 for r in results if isinstance(r, ValueError)) == 2


async def test_write_confirmations_are_not_retried():
    svc, _, _, gateway, _, a = await setup()
    await svc.decide({"user_id": "USR-ALICE", "username": "alice"}, str(a["action_id"]), True)
    assert gateway.retries_seen == [0]
