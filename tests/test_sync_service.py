from dataclasses import replace
from pathlib import Path, PurePosixPath

import pytest

from leondx_ai_sync.application.sync_service import SyncService
from leondx_ai_sync.config import AppConfig
from leondx_ai_sync.domain.errors import DeletionSafetyError
from leondx_ai_sync.domain.models import SyncStatus
from leondx_ai_sync.infrastructure.obsidian.markdown_reader import VaultPathError
from leondx_ai_sync.infrastructure.open_webui.client import OpenWebUIAPIError
from leondx_ai_sync.infrastructure.persistence.sqlite_state_store import SQLiteStateStore


class FakeRepository:
    def __init__(self) -> None:
        self.files: dict[str, bool] = {}
        self.created = 0
        self.updated: list[str] = []
        self.added: list[tuple[str, str]] = []
        self.removed: list[tuple[str, str]] = []
        self.fail_remove_once = False
        self.duplicate_on_create = False

    def create(self, path: Path, knowledge_id: str) -> str:
        self.created += 1
        if self.duplicate_on_create:
            raise OpenWebUIAPIError(
                "safe",
                operation="Knowledge file registration",
                status_code=400,
                error_code="duplicate_content",
            )
        file_id = f"file-{self.created}"
        self.files[file_id] = True
        return file_id

    def update_content(self, file_id: str, content: str) -> None:
        self.updated.append(file_id)

    def file_exists(self, file_id: str) -> bool:
        return self.files.get(file_id, False)

    def add_existing(self, file_id: str, knowledge_id: str) -> None:
        pair = (file_id, knowledge_id)
        if pair not in self.added:
            self.added.append(pair)

    def remove_from_knowledge(self, file_id: str, knowledge_id: str) -> None:
        if self.fail_remove_once:
            self.fail_remove_once = False
            raise OpenWebUIAPIError("safe", operation="move")
        self.removed.append((file_id, knowledge_id))


def setup(tmp_path: Path, **changes) -> tuple[SyncService, SQLiteStateStore, FakeRepository, Path]:
    vault = tmp_path / "vault"
    root = vault / "knowledge"
    root.mkdir(parents=True)
    config = AppConfig(
        vault_path=vault,
        open_webui_base_url="https://example.test",
        open_webui_knowledge_id="knowledge-1",
        sync_root=PurePosixPath("knowledge"),
    )
    config = replace(config, **changes)
    store = SQLiteStateStore(config.state_db_path)
    repo = FakeRepository()
    return SyncService(config, store, repo), store, repo, root


def test_create_unchanged_update_and_remote_404_recovery(tmp_path: Path) -> None:
    service, store, repo, root = setup(tmp_path)
    note = root / "note.md"
    note.write_text("first", encoding="utf-8")
    assert service.run().created == 1
    assert service.run().unchanged == 1
    note.write_text("second", encoding="utf-8")
    assert service.run().updated == 1
    tracked = store.get("note.md")
    repo.files[tracked.open_webui_file_id] = False
    note.write_text("third", encoding="utf-8")
    result = service.run()
    assert result.created == 1
    assert store.get("note.md").open_webui_file_id != tracked.open_webui_file_id


def test_mapping_move_failure_is_retryable(tmp_path: Path) -> None:
    service, store, repo, root = setup(tmp_path)
    note = root / "Group" / "note.md"
    note.parent.mkdir()
    note.write_text("content", encoding="utf-8")
    service.run()
    service.config = replace(service.config, knowledge_mapping=(("Group", "knowledge-2"),))
    repo.fail_remove_once = True
    assert service.run().failed == 1
    failed = store.get("Group/note.md")
    assert failed.status == SyncStatus.FAILED
    assert failed.knowledge_id == "knowledge-1"
    assert failed.pending_knowledge_id == "knowledge-2"
    assert service.run(retry_failed=True).moved == 1
    assert store.get("Group/note.md").knowledge_id == "knowledge-2"


def test_duplicate_content_is_not_failed_or_retried(tmp_path: Path) -> None:
    service, store, repo, root = setup(tmp_path)
    note = root / "note.md"
    note.write_text("existing content", encoding="utf-8")
    repo.duplicate_on_create = True

    result = service.run()
    assert result.failed == 0
    assert result.duplicate_content == 1
    assert store.get("note.md").status == SyncStatus.DUPLICATE_CONTENT
    assert store.counts().duplicate_content == 1

    created_before_retry = repo.created
    retry_result = service.run(retry_failed=True)
    assert retry_result.failed == 0
    assert retry_result.duplicate_content == 0
    assert repo.created == created_before_retry


def test_deletion_requires_both_confirmation_and_safety_limits(tmp_path: Path) -> None:
    service, store, repo, root = setup(tmp_path, sync_deletions=True)
    note = root / "note.md"
    note.write_text("content", encoding="utf-8")
    service.run()
    note.unlink()
    assert service.run().remote_deleted == 0
    with pytest.raises(DeletionSafetyError):
        service.run(confirm_deletions=True)
    service.config = replace(service.config, deletion_max_ratio=1.0)
    assert service.run(confirm_deletions=True).remote_deleted == 1
    assert repo.removed == [("file-1", "knowledge-1")]
    assert store.get("note.md").open_webui_file_id is None
    assert service.run(confirm_deletions=True).remote_deleted == 0
    assert repo.removed == [("file-1", "knowledge-1")]


def test_dry_run_does_not_create_database_or_call_api(tmp_path: Path) -> None:
    service, _store, repo, root = setup(tmp_path)
    (root / "note.md").write_text("content", encoding="utf-8")
    assert service.run(dry_run=True).created == 1
    assert repo.created == 0
    assert not service.config.state_db_path.exists()


def test_path_scope_rejects_escape_and_does_not_delete_unrelated(tmp_path: Path) -> None:
    service, store, _repo, root = setup(tmp_path)
    first = root / "first.md"
    second = root / "second.md"
    first.write_text("first", encoding="utf-8")
    second.write_text("second", encoding="utf-8")
    service.run()
    second.unlink()
    assert service.run(selected_path=first).deleted_local == 0
    assert store.get("second.md").status == SyncStatus.SYNCED
    with pytest.raises(VaultPathError, match="sync root"):
        service.run(selected_path=tmp_path / "outside.md")
