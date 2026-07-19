"""Transactional SQLite synchronization state."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from leondx_ai_sync.domain.errors import StateStoreError
from leondx_ai_sync.domain.models import StateCounts, SyncItem, SyncStatus, utc_now

SCHEMA_VERSION = 2


class SQLiteStateStore:
    """Short-lived connections keep CLI and watcher shutdown predictable."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def initialize(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._transaction() as connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)"
                )
                row = connection.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
                if row is None:
                    connection.execute(
                        "INSERT INTO schema_version(version) VALUES (?)", (SCHEMA_VERSION,)
                    )
                    self._create_sync_items(connection)
                elif row[0] == 1:
                    self._migrate_v1_to_v2(connection)
                elif row[0] == SCHEMA_VERSION:
                    self._create_sync_items(connection)
                else:
                    raise StateStoreError(f"状態DBのスキーマversion {row[0]}には対応していません")
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sync_runs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        finished_at TEXT NOT NULL,
                        outcome TEXT NOT NULL CHECK(outcome IN ('success', 'failure'))
                    )
                    """
                )
        except StateStoreError:
            raise
        except (OSError, sqlite3.Error) as error:
            raise StateStoreError(f"状態DBを初期化できません: {self.path}") from error

    @staticmethod
    def _create_sync_items(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sync_items (
                relative_path TEXT PRIMARY KEY,
                sha256 TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                modified_ns INTEGER NOT NULL,
                knowledge_id TEXT NOT NULL,
                open_webui_file_id TEXT,
                status TEXT NOT NULL CHECK(status IN
                    ('synced', 'pending', 'failed', 'duplicate_content', 'deleted_local')),
                last_synced_at TEXT,
                last_attempted_at TEXT,
                last_error_type TEXT,
                deleted_detected_at TEXT,
                pending_knowledge_id TEXT
            )
            """
        )

    def _migrate_v1_to_v2(self, connection: sqlite3.Connection) -> None:
        connection.execute("ALTER TABLE sync_items RENAME TO sync_items_v1")
        self._create_sync_items(connection)
        connection.execute(
            """
            INSERT INTO sync_items (
                relative_path, sha256, file_size, modified_ns, knowledge_id,
                open_webui_file_id, status, last_synced_at, last_attempted_at,
                last_error_type, deleted_detected_at, pending_knowledge_id
            )
            SELECT
                relative_path, sha256, file_size, modified_ns, knowledge_id,
                open_webui_file_id, status, last_synced_at, last_attempted_at,
                last_error_type, deleted_detected_at, pending_knowledge_id
            FROM sync_items_v1
            """
        )
        connection.execute("DROP TABLE sync_items_v1")
        connection.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION,))

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self.path)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN")
            yield connection
            connection.commit()
        except Exception:
            if connection is not None:
                connection.rollback()
            raise
        finally:
            if connection is not None:
                connection.close()

    def get(self, relative_path: str) -> SyncItem | None:
        return next(
            iter(self._query("SELECT * FROM sync_items WHERE relative_path = ?", (relative_path,))),
            None,
        )

    def list_all(self) -> tuple[SyncItem, ...]:
        return self._query("SELECT * FROM sync_items ORDER BY relative_path", ())

    def list_by_status(self, status: str) -> tuple[SyncItem, ...]:
        if status not in {item.value for item in SyncStatus}:
            raise StateStoreError("無効な同期状態です")
        return self._query(
            "SELECT * FROM sync_items WHERE status = ? ORDER BY relative_path", (status,)
        )

    def _query(self, sql: str, parameters: tuple[object, ...]) -> tuple[SyncItem, ...]:
        try:
            with sqlite3.connect(self.path) as connection:
                connection.row_factory = sqlite3.Row
                rows = connection.execute(sql, parameters).fetchall()
            return tuple(self._to_item(row) for row in rows)
        except sqlite3.Error as error:
            raise StateStoreError(f"状態DBを読み込めません: {self.path}") from error

    def upsert(self, item: SyncItem) -> None:
        try:
            with self._transaction() as connection:
                connection.execute(
                    """
                    INSERT INTO sync_items (
                        relative_path, sha256, file_size, modified_ns, knowledge_id,
                        open_webui_file_id, status, last_synced_at, last_attempted_at,
                        last_error_type, deleted_detected_at, pending_knowledge_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(relative_path) DO UPDATE SET
                        sha256=excluded.sha256,
                        file_size=excluded.file_size,
                        modified_ns=excluded.modified_ns,
                        knowledge_id=excluded.knowledge_id,
                        open_webui_file_id=excluded.open_webui_file_id,
                        status=excluded.status,
                        last_synced_at=excluded.last_synced_at,
                        last_attempted_at=excluded.last_attempted_at,
                        last_error_type=excluded.last_error_type,
                        deleted_detected_at=excluded.deleted_detected_at,
                        pending_knowledge_id=excluded.pending_knowledge_id
                    """,
                    (
                        item.relative_path,
                        item.sha256,
                        item.size_bytes,
                        item.modified_ns,
                        item.knowledge_id,
                        item.open_webui_file_id,
                        item.status.value,
                        item.last_synced_at,
                        item.last_attempted_at,
                        item.last_error_type,
                        item.deleted_detected_at,
                        item.pending_knowledge_id,
                    ),
                )
        except sqlite3.Error as error:
            raise StateStoreError(f"状態DBを更新できません: {self.path}") from error

    def counts(self) -> StateCounts:
        try:
            with sqlite3.connect(self.path) as connection:
                rows = dict(
                    connection.execute(
                        "SELECT status, COUNT(*) FROM sync_items GROUP BY status"
                    ).fetchall()
                )
                success = connection.execute(
                    "SELECT MAX(finished_at) FROM sync_runs WHERE outcome = 'success'"
                ).fetchone()[0]
                failure = connection.execute(
                    "SELECT MAX(finished_at) FROM sync_runs WHERE outcome = 'failure'"
                ).fetchone()[0]
            return StateCounts(
                synced=rows.get("synced", 0),
                pending=rows.get("pending", 0),
                failed=rows.get("failed", 0),
                duplicate_content=rows.get("duplicate_content", 0),
                deleted_local=rows.get("deleted_local", 0),
                last_success_at=success,
                last_failure_at=failure,
            )
        except sqlite3.Error as error:
            raise StateStoreError(f"状態DBの集計に失敗しました: {self.path}") from error

    def record_run(self, *, successful: bool) -> None:
        try:
            with self._transaction() as connection:
                connection.execute(
                    "INSERT INTO sync_runs(finished_at, outcome) VALUES (?, ?)",
                    (utc_now(), "success" if successful else "failure"),
                )
        except sqlite3.Error as error:
            raise StateStoreError("同期実行履歴を保存できません") from error

    @staticmethod
    def _to_item(row: sqlite3.Row) -> SyncItem:
        try:
            return SyncItem(
                relative_path=row["relative_path"],
                sha256=row["sha256"],
                size_bytes=row["file_size"],
                modified_ns=row["modified_ns"],
                knowledge_id=row["knowledge_id"],
                open_webui_file_id=row["open_webui_file_id"],
                status=SyncStatus(row["status"]),
                last_synced_at=row["last_synced_at"],
                last_attempted_at=row["last_attempted_at"],
                last_error_type=row["last_error_type"],
                deleted_detected_at=row["deleted_detected_at"],
                pending_knowledge_id=row["pending_knowledge_id"],
            )
        except (KeyError, ValueError) as error:
            raise StateStoreError("状態DBのレコード形式が不正です") from error
