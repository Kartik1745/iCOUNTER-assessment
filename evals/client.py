"""Thin HTTP client for the Nexora API, shared by the eval runner and the demo script (end-to-end, over SSE)."""
from __future__ import annotations

import json
import os
import subprocess

import httpx

API = os.environ.get("NEXORA_API", "http://localhost:8000")
MCP_ADMIN = os.environ.get("NEXORA_MCP_ADMIN", "http://localhost:8001/admin/faults")
PASSWORDS = {"alice": "alice-demo-pass", "bob": "bob-demo-pass", "carol": "carol-demo-pass"}


class NexoraClient:
    def __init__(self, username: str, base: str = API):
        self.http = httpx.Client(base_url=base, timeout=httpx.Timeout(300, connect=10))
        r = self.http.post("/api/login", json={"username": username, "password": PASSWORDS[username]})
        r.raise_for_status()
        self.user = r.json()["user"]
        self.http.headers["authorization"] = f"Bearer {r.json()['token']}"

    def new_session(self) -> str:
        return self.http.post("/api/sessions").raise_for_status().json()["session_id"]

    def chat(self, session_id: str, message: str) -> dict:
        """Send a message; return the final `done` event (answer, citations, tool_trace, warnings, pending_actions)."""
        done, error = None, None
        with self.http.stream("POST", f"/api/sessions/{session_id}/chat", json={"message": message}) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if line.startswith("data: "):
                    ev = json.loads(line[6:])
                    if ev["type"] == "done":
                        done = ev
                    elif ev["type"] == "error":
                        error = ev["message"]
        return done or {"answer": f"[error] {error}", "tool_trace": [], "citations": [], "rejected_citations": [],
                        "warnings": [error or "no response"], "pending_actions": []}

    def get(self, path: str) -> httpx.Response:
        return self.http.get(path)

    def memories(self) -> list[dict]:
        return self.http.get("/api/memories").raise_for_status().json()

    def clear_memories(self) -> None:
        for m in self.memories():
            self.http.delete(f"/api/memories/{m['memory_id']}")


def set_fault(tool: str, mode: str, token: str | None = None) -> None:
    token = token or os.environ.get("FAULT_ADMIN_TOKEN", "dev-fault-token")
    r = httpx.post(MCP_ADMIN, json={"tool": tool, "mode": mode, "timeout_sleep_s": 60}, headers={"x-admin-token": token}, timeout=5)
    if r.status_code == 404:
        raise SystemExit("Fault injection is disabled on the MCP server: set ENABLE_FAULT_INJECTION=true in .env and run `make up`.")
    r.raise_for_status()


def clear_faults(token: str | None = None) -> None:
    token = token or os.environ.get("FAULT_ADMIN_TOKEN", "dev-fault-token")
    httpx.delete(MCP_ADMIN, headers={"x-admin-token": token}, timeout=5).raise_for_status()


def compose(*args: str) -> None:
    subprocess.run(["docker", "compose", *args], check=True, capture_output=True, timeout=180)
