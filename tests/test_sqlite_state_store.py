import sqlite3
from pathlib import Path

import pytest

from leondx_ai_sync.domain.errors import StateStoreError
from leondx_ai_sync.domain.models import SyncItem, SyncStatus
from leondx_ai_sync.infrastructure.persistence.sqlite_state_store import (
    SCHEMA_VERSION,
    SQLiteStateStore,
)


def item(knowledge: str = "knowledge-1") -> SyncItem:
    return SyncItem(
        "folder/note.md",
        "a" * 64,
        12,
        123,
        knowledge,
        "file-1",
        SyncStatus.SYNCED,
    )


def test_initializes_and_updates_unique_relative_path(tmp_path: Path) -> None:
    path = tmp_path / "state" / "state.db"
    store = SQLiteStateStore(path)
    store.initialize()
    with sqlite3.connect(path) as connection:
        assert (
            connection.execute("SELECT version FROM schema_version").fetchone()[0] == SCHEMA_VERSION
        )

    store.upsert(item())
    store.upsert(item("knowledge-2"))
    assert len(store.list_all()) == 1
    assert store.get("folder/note.md").knowledge_id == "knowledge-2"


def test_failed_deleted_and_schema_mismatch_are_safe(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    store = SQLiteStateStore(path)
    store.initialize()
    store.upsert(item())
    failed = item()
    store.upsert(
        SyncItem(
            **{
                **{field: getattr(failed, field) for field in failed.__dataclass_fields__},
                "status": SyncStatus.FAILED,
                "last_error_type": "safe_error",
            }
        )
    )
    assert store.counts().failed == 1
    assert store.list_by_status("failed")[0].last_error_type == "safe_error"
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE schema_version SET version = 99")
    with pytest.raises(StateStoreError, match="スキーマ"):
        store.initialize()


def test_transaction_rolls_back(tmp_path: Path) -> None:
    store = SQLiteStateStore(tmp_path / "state.db")
    store.initialize()
    with pytest.raises(RuntimeError), store._transaction() as connection:
        connection.execute(
            "INSERT INTO sync_runs(finished_at, outcome) VALUES (?, ?)", ("now", "success")
        )
        raise RuntimeError("rollback")
    with sqlite3.connect(store.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0] == 0
