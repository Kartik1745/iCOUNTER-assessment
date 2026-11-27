"""Postgres-backed stores (PDF reqs 1, 2, 8): persistence, user isolation, memory update/retrieval with real embeddings."""
import pytest

from nexora.agent.actions import ActionStore
from nexora.api.auth import authenticate
from nexora.db.postgres import make_pool
from nexora.memory.session import SessionStore
from nexora.memory.user_memory import UserMemoryStore

pytestmark = pytest.mark.integration


@pytest.fixture
async def pool():
    p = make_pool()
    await p.open()
    yield p
    async with p.connection() as c:
        await c.execute("DELETE FROM user_memories WHERE user_id IN ('USR-ALICE', 'USR-BOB')")
        await c.execute("DELETE FROM sessions WHERE title LIKE 'itest%%'")
    await p.close()


async def test_sessions_persist_and_are_isolated(pool):
    s = SessionStore(pool)
    a = await s.create("USR-ALICE")
    await s.set_title(a["session_id"], "itest session")
    await s.add_message(a["session_id"], 1, "user", "hello")
    await s.add_evidence(a["session_id"], 1, [{"citation": "doc:x.md#S", "label": "x"}])
    assert [m["content"] for m in await s.messages("USR-ALICE", str(a["session_id"]))] == ["hello"]
    assert await s.get("USR-BOB", str(a["session_id"])) is None
    assert await s.messages("USR-BOB", str(a["session_id"])) == []
    assert not await s.delete("USR-BOB", str(a["session_id"]))
    assert await s.get("USR-ALICE", "not-a-uuid") is None
    assert await s.evidence(a["session_id"]) == {"doc:x.md#S"}
    assert await s.delete("USR-ALICE", str(a["session_id"]))


async def test_memory_dedupe_updates_and_retrieval_is_scoped(pool):
    m = UserMemoryStore(pool)
    first = await m.save("USR-ALICE", "profile", "User is on the Identity Platform team (TEAM-ID).")
    again = await m.save("USR-ALICE", "profile", "The user is on the Identity Platform team (TEAM-ID).")
    assert first["action"] == "created" and again["action"] == "updated" and again["memory_id"] == first["memory_id"]
    await m.save("USR-ALICE", "preference", "Prefers brief answers.")
    await m.save("USR-ALICE", "fact", "Is preparing the Q4 reliability review for SupportHub.")
    await m.save("USR-ALICE", "fact", "Likes hiking on weekends.")
    got = await m.retrieve("USR-ALICE", "Which open tickets affect my team's services?")
    kinds = [x["kind"] for x in got]
    assert kinds.count("profile") == 1 and kinds.count("preference") == 1  # always included regardless of similarity
    assert await m.retrieve("USR-BOB", "Which team am I on?") == []
    assert not await m.delete("USR-BOB", first["memory_id"])
    assert await m.delete("USR-ALICE", first["memory_id"])


async def test_actions_are_scoped(pool):
    s, a = SessionStore(pool), ActionStore(pool)
    sess = await s.create("USR-ALICE")
    await s.set_title(sess["session_id"], "itest actions")
    act = await a.create("USR-ALICE", sess["session_id"], "tickets_create", {"title": "t"})
    assert (await a.get("USR-ALICE", str(act["action_id"])))["status"] == "pending"
    assert await a.get("USR-BOB", str(act["action_id"])) is None
    assert len(await a.for_session("USR-ALICE", sess["session_id"])) == 1


async def test_login_checks_bcrypt_hash(pool):
    assert (await authenticate(pool, "alice", "alice-demo-pass"))["user_id"] == "USR-ALICE"
    assert await authenticate(pool, "alice", "wrong") is None
    assert await authenticate(pool, "nobody", "x") is None


async def test_action_claim_is_atomic_under_concurrency(pool):
    import asyncio
    s, a = SessionStore(pool), ActionStore(pool)
    sess = await s.create("USR-ALICE")
    await s.set_title(sess["session_id"], "itest claim")
    act = await a.create("USR-ALICE", sess["session_id"], "tickets_create", {"title": "t"})
    claims = await asyncio.gather(*[a.claim("USR-ALICE", str(act["action_id"]), "executing") for _ in range(5)])
    assert sum(c is not None for c in claims) == 1
    assert await a.claim("USR-BOB", str(act["action_id"]), "executing") is None
