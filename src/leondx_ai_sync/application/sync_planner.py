"""Pure incremental synchronization planning."""

from __future__ import annotations

from leondx_ai_sync.domain.models import (
    FileSnapshot,
    SyncAction,
    SyncItem,
    SyncPlanItem,
    SyncStatus,
)


def build_plan(
    current: tuple[FileSnapshot, ...],
    previous: tuple[SyncItem, ...],
    *,
    retry_failed: bool = False,
    detect_deletions: bool = True,
    include_recorded_deletions: bool = False,
) -> tuple[SyncPlanItem, ...]:
    old = {item.relative_path: item for item in previous}
    present = {item.relative_path for item in current}
    plan: list[SyncPlanItem] = []
    for snapshot in current:
        stored = old.get(snapshot.relative_path)
        if snapshot.validation_error or snapshot.knowledge_id is None:
            plan.append(
                SyncPlanItem(
                    SyncAction.SKIP,
                    snapshot.relative_path,
                    snapshot,
                    stored,
                    snapshot.validation_error or "knowledge_missing",
                )
            )
        elif stored is not None and stored.status == SyncStatus.FAILED and not retry_failed:
            plan.append(
                SyncPlanItem(
                    SyncAction.SKIP, snapshot.relative_path, snapshot, stored, "retry_required"
                )
            )
        elif (
            stored is not None
            and stored.status == SyncStatus.DUPLICATE_CONTENT
            and stored.sha256 == snapshot.sha256
            and snapshot.knowledge_id
            in {stored.knowledge_id, stored.pending_knowledge_id}
        ):
            plan.append(
                SyncPlanItem(
                    SyncAction.SKIP,
                    snapshot.relative_path,
                    snapshot,
                    stored,
                    "duplicate_content",
                )
            )
        elif stored is None or not stored.open_webui_file_id:
            plan.append(SyncPlanItem(SyncAction.CREATE, snapshot.relative_path, snapshot, stored))
        elif stored.status == SyncStatus.FAILED and retry_failed:
            action = (
                SyncAction.MOVE
                if stored.knowledge_id != snapshot.knowledge_id
                else SyncAction.RETRY
            )
            plan.append(SyncPlanItem(action, snapshot.relative_path, snapshot, stored))
        elif stored.knowledge_id != snapshot.knowledge_id:
            plan.append(SyncPlanItem(SyncAction.MOVE, snapshot.relative_path, snapshot, stored))
        elif stored.sha256 != snapshot.sha256:
            plan.append(SyncPlanItem(SyncAction.UPDATE, snapshot.relative_path, snapshot, stored))
        elif stored.status == SyncStatus.SYNCED:
            plan.append(
                SyncPlanItem(SyncAction.UNCHANGED, snapshot.relative_path, snapshot, stored)
            )
        else:
            plan.append(SyncPlanItem(SyncAction.RETRY, snapshot.relative_path, snapshot, stored))
    if detect_deletions:
        for stored in previous:
            if stored.relative_path not in present and (
                stored.status != SyncStatus.DELETED_LOCAL or include_recorded_deletions
            ):
                plan.append(
                    SyncPlanItem(SyncAction.DELETE_LOCAL, stored.relative_path, previous=stored)
                )
    return tuple(sorted(plan, key=lambda item: item.relative_path))
