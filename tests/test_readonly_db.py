"""Read-only constraints: the service's own connection cannot write, only named parameterized queries run, and
running every case leaves the database file byte-for-byte unchanged."""
from __future__ import annotations

import hashlib
import re
import sqlite3

import pytest

from db import QUERIES, ReadOnlyDB, UnknownQuery


@pytest.mark.parametrize("sql", [
    "INSERT INTO staff VALUES ('ST-999', 'x', 'claims_manager', 'x', 'x')",
    "UPDATE claims SET status = 'settled' WHERE claim_no = 'CL-26-9999901'",
    "DELETE FROM payments",
    "DROP TABLE claims",
    "CREATE TABLE evil (x)",
    "ATTACH DATABASE ':memory:' AS other",
    "PRAGMA query_only = OFF",
])
def test_writes_fail_on_the_service_connection(service, sql):
    conn = service.db.raw_connection_for_tests
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute(sql)
    assert service.db.fetch_one("claim", claim_no="CL-26-9999901")["status"] == "assessed"


def test_only_named_queries_run(service):
    with pytest.raises(UnknownQuery):
        service.db.fetch("SELECT * FROM customers")


def test_every_query_uses_bound_parameters():
    for name, sql in QUERIES.items():
        assert "{" not in sql and "%" not in sql, name
        assert re.findall(r":\w+", sql) or name == "", name


def test_injection_text_stays_a_parameter(service, ask):
    hostile = "CL-26-9999901' OR '1'='1"
    assert service.db.fetch_one("claim", claim_no=hostile) is None
    resp, _ = ask("CU-99901", "customer", f"Status of claim {hostile}; DROP TABLE claims;--")
    assert service.db.fetch_one("claim", claim_no="CL-26-9999901") is not None
    assert resp.value != "settled"


def test_database_file_unchanged_after_all_cases(world, tmp_path, cases):
    import ask_harness

    svc = ask_harness.build_service(world, tmp_path)
    path = tmp_path / "synthetic_claims.db"
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    ask_harness.run_cases(svc, cases)
    svc.db.close()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_opening_a_missing_database_does_not_create_it(tmp_path):
    with pytest.raises(sqlite3.OperationalError):
        ReadOnlyDB(tmp_path / "missing.db")
    assert not (tmp_path / "missing.db").exists()


def test_free_text_columns_are_never_selected():
    for sql in QUERIES.values():
        assert "remarks" not in sql and not re.search(r"\btext\b", sql)
