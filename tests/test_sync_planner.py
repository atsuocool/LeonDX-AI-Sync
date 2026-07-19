from pathlib import Path

from leondx_ai_sync.application.sync_planner import build_plan
from leondx_ai_sync.domain.models import (
    FileSnapshot,
    SyncAction,
    SyncItem,
    SyncStatus,
)


def snapshot(hash_value: str = "new", knowledge: str | None = "knowledge-1") -> FileSnapshot:
    return FileSnapshot(Path("note.md"), "note.md", hash_value, 10, 1, knowledge)


def stored(
    hash_value: str = "old",
    knowledge: str = "knowledge-1",
    status: SyncStatus = SyncStatus.SYNCED,
) -> SyncItem:
    return SyncItem("note.md", hash_value, 10, 1, knowledge, "file-1", status)


def test_planner_classifies_create_update_unchanged_move_and_delete() -> None:
    assert build_plan((snapshot(),), ())[0].action == SyncAction.CREATE
    assert build_plan((snapshot(),), (stored(),))[0].action == SyncAction.UPDATE
    assert build_plan((snapshot("old"),), (stored(),))[0].action == SyncAction.UNCHANGED
    assert build_plan((snapshot("old", "knowledge-2"),), (stored(),))[0].action == SyncAction.MOVE
    assert build_plan((), (stored(),))[0].action == SyncAction.DELETE_LOCAL


def test_failed_requires_explicit_retry() -> None:
    failed = stored(status=SyncStatus.FAILED)
    assert build_plan((snapshot(),), (failed,))[0].action == SyncAction.SKIP
    assert build_plan((snapshot(),), (failed,), retry_failed=True)[0].action == SyncAction.RETRY


def test_duplicate_is_not_retried_until_content_or_knowledge_changes() -> None:
    duplicate = SyncItem(
        "note.md",
        "old",
        10,
        1,
        "knowledge-1",
        None,
        SyncStatus.DUPLICATE_CONTENT,
    )
    unchanged = build_plan((snapshot("old"),), (duplicate,), retry_failed=True)[0]
    assert unchanged.action == SyncAction.SKIP
    assert unchanged.reason == "duplicate_content"
    assert build_plan((snapshot("new"),), (duplicate,))[0].action == SyncAction.CREATE
    assert (
        build_plan((snapshot("old", "knowledge-2"),), (duplicate,))[0].action
        == SyncAction.CREATE
    )
    pending_move_duplicate = SyncItem(
        "note.md",
        "old",
        10,
        1,
        "knowledge-1",
        "file-1",
        SyncStatus.DUPLICATE_CONTENT,
        pending_knowledge_id="knowledge-2",
    )
    assert (
        build_plan(
            (snapshot("old", "knowledge-2"),),
            (pending_move_duplicate,),
            retry_failed=True,
        )[0].action
        == SyncAction.SKIP
    )
