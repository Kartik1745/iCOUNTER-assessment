"""Ingestion entry point.

    python -m nexora.ingest.cli all        # schema + seed + graph + vectors
    python -m nexora.ingest.cli schema|seed|graph|vectors
"""
from __future__ import annotations

import argparse
import json

from nexora.config import settings
from nexora.db.neo4j import sync_driver
from nexora.db.postgres import apply_schema, connect_sync
from nexora.ingest.graph_builder import build_graph, load_employees
from nexora.ingest.seed_loader import load_seed
from nexora.ingest.vector_ingest import ingest_vectors
from nexora.kb.parser import parse_kb


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("step", choices=["all", "schema", "seed", "graph", "vectors"])
    step = p.parse_args(argv).step
    s = settings()
    report: dict[str, object] = {}
    if step in ("all", "schema"):
        apply_schema()
        report["schema"] = "applied"
    if step in ("all", "seed"):
        with connect_sync() as conn:
            report["seed"] = load_seed(conn, s.seed_dir)
    if step in ("all", "graph"):
        with sync_driver() as drv:
            report["graph"] = build_graph(drv, parse_kb(s.kb_dir), load_employees(s.seed_dir))
    if step in ("all", "vectors"):
        with connect_sync() as conn:
            report["vectors"] = ingest_vectors(conn, s.kb_dir)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
