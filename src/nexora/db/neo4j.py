"""Neo4j driver factories."""
from __future__ import annotations

from neo4j import AsyncGraphDatabase, GraphDatabase

from nexora.config import settings


def sync_driver():
    s = settings()
    return GraphDatabase.driver(s.neo4j_uri, auth=(s.neo4j_user, s.neo4j_password))


def async_driver():
    s = settings()
    return AsyncGraphDatabase.driver(
        s.neo4j_uri, auth=(s.neo4j_user, s.neo4j_password),
        connection_timeout=s.backend_timeout_s, connection_acquisition_timeout=s.backend_timeout_s,
    )
