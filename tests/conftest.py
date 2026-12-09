"""
Isolated pytest fixtures for OpenGate pre-production test suite.
Guarantees that tests NEVER touch or mutate OpenGate/database/vpn_bot.db.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Ensure a temporary DB_PATH and safe dummy secrets are active BEFORE importing project modules
_SESSION_TMP_DIR = tempfile.mkdtemp(prefix="opengate_pytest_")
os.environ["DB_PATH"] = str(Path(_SESSION_TMP_DIR) / "bootstrap.db")
os.environ.setdefault("BOT_TOKEN", "123456789:TEST_AUDIT_SUITE_TOKEN_ABCDEF")
os.environ.setdefault("ADMIN_IDS", "900000001")


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Provides a fresh, migrated v39 SQLite WAL database per test function."""
    db_file = tmp_path / "test_vpn_bot.db"
    monkeypatch.setenv("DB_PATH", str(db_file))

    import database.connection as db_conn
    monkeypatch.setattr(db_conn, "DB_PATH", db_file)

    from database.migrations import run_migrations
    run_migrations()
    return db_file
