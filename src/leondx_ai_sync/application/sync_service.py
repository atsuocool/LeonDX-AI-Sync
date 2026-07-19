"""Incremental synchronization orchestration without infrastructure details."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from leondx_ai_sync.application.sync_planner import build_plan
from leondx_ai_sync.config import AppConfig
from leondx_ai_sync.domain.errors import DeletionSafetyError, SyncError
from leondx_ai_sync.domain.models import (
    FileSnapshot,
    SyncAction,
    SyncItem,
    SyncResult,
    SyncStatus,
    utc_now,
)
from leondx_ai_sync.domain.ports import KnowledgeRepository, StateStore
from leondx_ai_sync.infrastructure.obsidian.hashing import sha256_file
from leondx_ai_sync.infrastructure.obsidian.markdown_reader import MarkdownReader, VaultPathError
from leondx_ai_sync.infrastructure.open_webui.client import OpenWebUIAPIError


class SyncService:
    def __init__(
        self,
        config: AppConfig,
        store: StateStore,
        repository: KnowledgeRepository,
    ) -> None:
        self.config = config
        self.store = store
        self.repository = repository

    def run(
        self,
        *,
        dry_run: bool = False,
        full: bool = False,
        selected_path: Path | None = None,
        knowledge_override: str | None = None,
        retry_failed: bool = False,
        confirm_deletions: bool = False,
    ) -> SyncResult:
        snapshots, partial = self._snapshots(selected_path, knowledge_override)
        previous = self._load_previous(dry_run)
        if retry_failed:
            failed_paths = {
                item.relative_path for item in previous if item.status == SyncStatus.FAILED
            }
            snapshots = tuple(item for item in snapshots if item.relative_path in failed_paths)
            previous = tuple(item for item in previous if item.relative_path in failed_paths)
            partial = True
        remote_delete = self.config.sync_deletions and confirm_deletions
        plan = build_plan(
            snapshots,
            previous,
            retry_failed=retry_failed,
            detect_deletions=not partial,
            include_recorded_deletions=remote_delete,
        )
        deletions = [item for item in plan if item.action == SyncAction.DELETE_LOCAL]
        if remote_delete:
            self._validate_deletion_batch(len(deletions), len(previous))

        result = SyncResult()
        for planned in plan:
            if dry_run:
                self._record_dry_run(result, planned.action, planned.relative_path)
                continue
            try:
                self._execute(planned, result, full=full, remote_delete=remote_delete)
            except (OpenWebUIAPIError, OSError, UnicodeError, SyncError) as error:
                if (
                    isinstance(error, OpenWebUIAPIError)
                    and error.error_code == "duplicate_content"
                ):
                    self._mark_duplicate_content(planned)
                    result.duplicate_content += 1
                    result.add_action(
                        planned.relative_path, planned.action.value, "duplicate_content"
                    )
                else:
                    self._mark_failed(planned, type(error).__name__)
                    result.failed += 1
                    result.add_action(planned.relative_path, planned.action.value, "failed")
        if not dry_run:
            self.store.record_run(successful=result.failed == 0)
        return result

    def _load_previous(self, dry_run: bool) -> tuple[SyncItem, ...]:
        self.config.validate_state_db_location()
        if dry_run and not self.config.state_db_path.exists():
            return ()
        self.store.initialize()
        return self.store.list_all()

    def _snapshots(
        self, selected_path: Path | None, knowledge_override: str | None
    ) -> tuple[tuple[FileSnapshot, ...], bool]:
        root = self.config.sync_root_path
        reader = MarkdownReader(root)
        if selected_path is None:
            documents = reader.scan()
            partial = False
        else:
            configured = selected_path.expanduser()
            candidate = configured if configured.is_absolute() else root / configured
            candidate = candidate.absolute()
            try:
                candidate.relative_to(root.absolute())
            except ValueError as error:
                raise VaultPathError("--pathはsync root配下を指定してください") from error
            if candidate.is_dir() and not candidate.is_symlink():
                documents = MarkdownReader(candidate).scan()
                documents = tuple(
                    replace(
                        document,
                        relative_path=document.absolute_path.relative_to(root.resolve(strict=True)),
                    )
                    for document in documents
                )
            else:
                documents = (reader.get_markdown(candidate),)
            partial = True

        snapshots: list[FileSnapshot] = []
        max_bytes = int(self.config.max_file_size_mb * 1024 * 1024)
        for document in documents:
            knowledge_id = knowledge_override or self.config.resolve_knowledge(
                document.relative_path.as_posix()
            )
            validation_error = "file_too_large" if document.size_bytes > max_bytes else None
            stat = document.absolute_path.stat()
            snapshots.append(
                FileSnapshot(
                    absolute_path=document.absolute_path,
                    relative_path=document.relative_path.as_posix(),
                    sha256=sha256_file(document.absolute_path),
                    size_bytes=document.size_bytes,
                    modified_ns=stat.st_mtime_ns,
                    knowledge_id=knowledge_id,
                    validation_error=validation_error,
                )
            )
        return tuple(snapshots), partial

    def _execute(self, planned, result: SyncResult, *, full: bool, remote_delete: bool) -> None:
        action = planned.action
        if action == SyncAction.UNCHANGED:
            if (
                full
                and planned.previous
                and planned.previous.open_webui_file_id
                and not self.repository.file_exists(planned.previous.open_webui_file_id)
            ):
                self._create(planned.current, planned.previous, result)
                return
            result.unchanged += 1
            result.add_action(planned.relative_path, action.value, "unchanged")
        elif action == SyncAction.SKIP:
            if planned.reason in {"knowledge_missing", "file_too_large"}:
                self._mark_failed(planned, planned.reason)
                result.failed += 1
                result.add_action(planned.relative_path, action.value, "failed")
                return
            if planned.reason == "duplicate_content":
                result.duplicate_content += 1
                result.add_action(planned.relative_path, action.value, "duplicate_content")
                return
            result.skipped += 1
            result.add_action(planned.relative_path, action.value, planned.reason or "skipped")
        elif action == SyncAction.CREATE:
            self._create(planned.current, planned.previous, result)
        elif action in {SyncAction.UPDATE, SyncAction.RETRY}:
            self._update(planned.current, planned.previous, result)
        elif action == SyncAction.MOVE:
            self._move(planned.current, planned.previous, result)
        elif action == SyncAction.DELETE_LOCAL:
            self._delete(planned.previous, result, remote_delete)

    def _create(
        self, current: FileSnapshot | None, previous: SyncItem | None, result: SyncResult
    ) -> None:
        if current is None or current.knowledge_id is None:
            raise SyncError("新規同期情報が不足しています")
        pending = self._item(current, previous, status=SyncStatus.PENDING, file_id=None)
        self.store.upsert(pending)
        file_id = self.repository.create(current.absolute_path, current.knowledge_id)
        self.store.upsert(self._item(current, pending, status=SyncStatus.SYNCED, file_id=file_id))
        result.created += 1
        result.add_action(current.relative_path, SyncAction.CREATE.value, "synced")

    def _update(
        self, current: FileSnapshot | None, previous: SyncItem | None, result: SyncResult
    ) -> None:
        if current is None or previous is None or not previous.open_webui_file_id:
            self._create(current, previous, result)
            return
        if not self.repository.file_exists(previous.open_webui_file_id):
            self._create(current, previous, result)
            return
        self.store.upsert(replace(previous, status=SyncStatus.PENDING, last_attempted_at=utc_now()))
        content = current.absolute_path.read_text(encoding="utf-8")
        self.repository.update_content(previous.open_webui_file_id, content)
        self.store.upsert(
            self._item(
                current,
                previous,
                status=SyncStatus.SYNCED,
                file_id=previous.open_webui_file_id,
            )
        )
        result.updated += 1
        result.add_action(current.relative_path, SyncAction.UPDATE.value, "synced")

    def _move(
        self, current: FileSnapshot | None, previous: SyncItem | None, result: SyncResult
    ) -> None:
        if (
            current is None
            or current.knowledge_id is None
            or previous is None
            or not previous.open_webui_file_id
        ):
            self._create(current, previous, result)
            return
        if not self.repository.file_exists(previous.open_webui_file_id):
            self._create(current, previous, result)
            return
        pending = replace(
            previous,
            status=SyncStatus.PENDING,
            pending_knowledge_id=current.knowledge_id,
            last_attempted_at=utc_now(),
        )
        self.store.upsert(pending)
        self.repository.add_existing(previous.open_webui_file_id, current.knowledge_id)
        if previous.sha256 != current.sha256:
            self.repository.update_content(
                previous.open_webui_file_id, current.absolute_path.read_text(encoding="utf-8")
            )
        self.repository.remove_from_knowledge(previous.open_webui_file_id, previous.knowledge_id)
        self.store.upsert(
            self._item(
                current,
                previous,
                status=SyncStatus.SYNCED,
                file_id=previous.open_webui_file_id,
            )
        )
        result.moved += 1
        result.add_action(current.relative_path, SyncAction.MOVE.value, "synced")

    def _delete(self, previous: SyncItem | None, result: SyncResult, remote_delete: bool) -> None:
        if previous is None:
            return
        remote_deleted = False
        remote_absent = False
        if remote_delete and previous.open_webui_file_id:
            if self.repository.file_exists(previous.open_webui_file_id):
                self.repository.remove_from_knowledge(
                    previous.open_webui_file_id, previous.knowledge_id
                )
                remote_deleted = True
            else:
                remote_absent = True
        self.store.upsert(
            replace(
                previous,
                open_webui_file_id=None
                if remote_deleted or remote_absent
                else previous.open_webui_file_id,
                status=SyncStatus.DELETED_LOCAL,
                deleted_detected_at=utc_now(),
                last_attempted_at=utc_now(),
                last_error_type=None,
            )
        )
        result.deleted_local += 1
        result.remote_deleted += int(remote_deleted)
        result.add_action(previous.relative_path, SyncAction.DELETE_LOCAL.value, "recorded")

    def _mark_failed(self, planned, error_type: str) -> None:
        now = utc_now()
        if planned.previous is not None:
            pending_knowledge = (
                planned.current.knowledge_id
                if planned.action == SyncAction.MOVE and planned.current
                else planned.previous.pending_knowledge_id
            )
            self.store.upsert(
                replace(
                    planned.previous,
                    status=SyncStatus.FAILED,
                    last_attempted_at=now,
                    last_error_type=error_type,
                    pending_knowledge_id=pending_knowledge,
                )
            )
        elif planned.current:
            self.store.upsert(
                self._item(
                    planned.current,
                    None,
                    status=SyncStatus.FAILED,
                    file_id=None,
                    error_type=error_type,
                )
            )

    def _mark_duplicate_content(self, planned) -> None:
        if planned.current is None:
            return
        previous = planned.previous
        if planned.action == SyncAction.MOVE and previous is not None:
            self.store.upsert(
                replace(
                    previous,
                    status=SyncStatus.DUPLICATE_CONTENT,
                    last_attempted_at=utc_now(),
                    last_error_type="duplicate_content",
                    pending_knowledge_id=planned.current.knowledge_id,
                )
            )
            return
        self.store.upsert(
            self._item(
                planned.current,
                previous,
                status=SyncStatus.DUPLICATE_CONTENT,
                file_id=previous.open_webui_file_id if previous else None,
                error_type="duplicate_content",
            )
        )

    @staticmethod
    def _item(
        current: FileSnapshot,
        previous: SyncItem | None,
        *,
        status: SyncStatus,
        file_id: str | None,
        error_type: str | None = None,
    ) -> SyncItem:
        now = utc_now()
        return SyncItem(
            relative_path=current.relative_path,
            sha256=current.sha256,
            size_bytes=current.size_bytes,
            modified_ns=current.modified_ns,
            knowledge_id=current.knowledge_id or (previous.knowledge_id if previous else ""),
            open_webui_file_id=file_id,
            status=status,
            last_synced_at=now
            if status == SyncStatus.SYNCED
            else (previous.last_synced_at if previous else None),
            last_attempted_at=now,
            last_error_type=error_type,
            deleted_detected_at=None,
            pending_knowledge_id=None,
        )

    def _validate_deletion_batch(self, count: int, total: int) -> None:
        if count == 0:
            return
        ratio = count / max(total, 1)
        if count > self.config.deletion_max_count or ratio > self.config.deletion_max_ratio:
            raise DeletionSafetyError(
                "削除候補が安全上限を超えました。dry-runで対象と設定を確認してください"
            )

    @staticmethod
    def _record_dry_run(result: SyncResult, action: SyncAction, path: str) -> None:
        counter = {
            SyncAction.CREATE: "created",
            SyncAction.UPDATE: "updated",
            SyncAction.MOVE: "moved",
            SyncAction.UNCHANGED: "unchanged",
            SyncAction.SKIP: "skipped",
            SyncAction.DELETE_LOCAL: "deleted_local",
            SyncAction.RETRY: "updated",
        }[action]
        setattr(result, counter, getattr(result, counter) + 1)
        result.add_action(path, action.value, "dry-run")
