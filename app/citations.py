"""Citation validation: a source survives only if the worker was actually handed that exact chunk, or actually
read a permitted row from that table in this request."""
from __future__ import annotations

from auth import ScopedReader
from evidence import EvidenceLedger
from handbooks.base import WorkerResult

DB_TABLE_ORDER = ("claims", "claim_items", "policies", "payments", "surveys", "grievances", "customers", "garages")


def db_source(tables: set[str]) -> str:
    return "database: " + ", ".join(t for t in DB_TABLE_ORDER if t in tables)


def validate_sources(result: WorkerResult, ledger: EvidenceLedger, reader: ScopedReader) -> tuple[list[str], list[str]]:
    """Returns (kept document citations, full sources list)."""
    allowed = ledger.citations()
    docs = list(dict.fromkeys(c for c in result.citations if c in allowed))
    tables = {t for t in result.db_tables if t in reader.tables_read}
    return docs, docs + ([db_source(tables)] if tables else [])
