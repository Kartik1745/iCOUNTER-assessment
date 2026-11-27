"""Authentication: demo users log in with username/password and receive a signed JWT.

The user identity used for every session, memory and action query is taken from the verified token only;
no endpoint accepts a user_id from the client.
"""
from __future__ import annotations

import datetime as dt

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from nexora.config import settings
from nexora.db.postgres import query

bearer = HTTPBearer(auto_error=False)
ALGO = "HS256"


def issue_token(user: dict) -> str:
    s = settings()
    now = dt.datetime.now(dt.timezone.utc)
    claims = {"sub": user["user_id"], "usr": user["username"], "name": user["display_name"],
              "iat": now, "exp": now + dt.timedelta(minutes=s.jwt_ttl_minutes)}
    return jwt.encode(claims, s.jwt_secret, algorithm=ALGO)


def decode_token(token: str) -> dict:
    try:
        claims = jwt.decode(token, settings().jwt_secret, algorithms=[ALGO], options={"require": ["sub", "exp"]})
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="invalid or expired token")
    return {"user_id": claims["sub"], "username": claims["usr"], "display_name": claims.get("name", claims["usr"])}


async def authenticate(pool, username: str, password: str) -> dict | None:
    rows = await query(pool, "SELECT user_id, username, display_name, password_hash FROM users WHERE username = %s", (username,))
    row = rows[0] if rows else None
    if not row or not bcrypt.checkpw(password.encode(), row["password_hash"].encode()):
        return None
    return {k: row[k] for k in ("user_id", "username", "display_name")}


async def current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    if creds is None or creds.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="missing bearer token")
    return decode_token(creds.credentials)
