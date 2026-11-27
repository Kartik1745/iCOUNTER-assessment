"""Load the synthetic "external systems" seed (HR directory, on-call, tickets, infra) and demo users."""
from __future__ import annotations

import json
from pathlib import Path

import bcrypt


def _upsert(conn, table: str, key: str, rows: list[dict]) -> int:
    for row in rows:
        cols = list(row)
        updates = ", ".join(f"{c}=EXCLUDED.{c}" for c in cols if c != key)
        conn.execute(
            f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
            f"ON CONFLICT ({key}) DO UPDATE SET {updates}",
            [row[c] for c in cols],
        )
    return len(rows)


def load_seed(conn, seed_dir: Path) -> dict[str, int]:
    read = lambda n: json.loads((seed_dir / n).read_text())
    infra = read("infra.json")
    users = [{"user_id": u["user_id"], "username": u["username"], "display_name": u["display_name"],
              "password_hash": bcrypt.hashpw(u["password"].encode(), bcrypt.gensalt()).decode()} for u in read("users.json")]
    counts = {}
    with conn.transaction():
        counts["users"] = _upsert(conn, "users", "user_id", users)
        counts["employees"] = _upsert(conn, "employees", "employee_id", read("employees.json"))
        counts["oncall_rotations"] = _upsert(conn, "oncall_rotations", "rotation_id", read("oncall.json"))
        counts["tickets"] = _upsert(conn, "tickets", "ticket_id", read("tickets.json"))
        counts["clusters"] = _upsert(conn, "clusters", "cluster_id", infra["clusters"])
        counts["deployments"] = _upsert(conn, "deployments", "deployment_id", infra["deployments"])
        counts["certificates"] = _upsert(conn, "certificates", "cert_id", infra["certificates"])
        counts["service_health"] = _upsert(conn, "service_health", "service_id", infra["service_health"])
    return counts
