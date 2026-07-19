"""Domain models that do not depend on external services."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path


@dataclass(frozen=True, slots=True)
class MarkdownDocument:
    """Metadata for one Markdown document discovered in an Obsidian Vault."""

    absolute_path: Path
    relative_path: Path
    size_bytes: int


@dataclass(frozen=True, slots=True)
class Knowledge:
    """A minimal Open WebUI Knowledge representation."""

    id: str
    name: str
    description: str = ""
    write_access: bool | None = None


@dataclass(frozen=True, slots=True)
class UploadedFile:
    """A file accepted by Open WebUI's upload API."""

    id: str
    filename: str


@dataclass(frozen=True, slots=True)
class KnowledgeRegistration:
    """Result of uploading and registering one file to Knowledge."""

    knowledge_id: str
    file_id: str
    filename: str


class SyncStatus(StrEnum):
    """Persistent lifecycle state for one relative path."""

    SYNCED = "synced"
    PENDING = "pending"
    FAILED = "failed"
    DUPLICATE_CONTENT = "duplicate_content"
    DELETED_LOCAL = "deleted_local"


class SyncAction(StrEnum):
    """A planner decision that can be rendered or executed."""

    CREATE = "create"
    UPDATE = "update"
    MOVE = "move"
    UNCHANGED = "unchanged"
    DELETE_LOCAL = "delete_local"
    RETRY = "retry"
    SKIP = "skip"


@dataclass(frozen=True, slots=True)
class FileSnapshot:
    """Current filesystem metadata without Markdown content."""

    absolute_path: Path
    relative_path: str
    sha256: str
    size_bytes: int
    modified_ns: int
    knowledge_id: str | None
    validation_error: str | None = None


@dataclass(frozen=True, slots=True)
class SyncItem:
    """Persisted synchronization state for one relative path."""

    relative_path: str
    sha256: str
    size_bytes: int
    modified_ns: int
    knowledge_id: str
    open_webui_file_id: str | None
    status: SyncStatus
    last_synced_at: str | None = None
    last_attempted_at: str | None = None
    last_error_type: str | None = None
    deleted_detected_at: str | None = None
    pending_knowledge_id: str | None = None


@dataclass(frozen=True, slots=True)
class SyncPlanItem:
    """One safe action produced by the planner."""

    action: SyncAction
    relative_path: str
    current: FileSnapshot | None = None
    previous: SyncItem | None = None
    reason: str | None = None


@dataclass(slots=True)
class SyncResult:
    """Sanitized aggregate result for CLI and JSON output."""

    created: int = 0
    updated: int = 0
    moved: int = 0
    unchanged: int = 0
    skipped: int = 0
    failed: int = 0
    duplicate_content: int = 0
    deleted_local: int = 0
    remote_deleted: int = 0
    actions: list[dict[str, str]] = field(default_factory=list)

    def add_action(self, path: str, action: str, status: str) -> None:
        self.actions.append({"path": path, "action": action, "status": status})


@dataclass(frozen=True, slots=True)
class StateCounts:
    synced: int = 0
    pending: int = 0
    failed: int = 0
    duplicate_content: int = 0
    deleted_local: int = 0
    last_success_at: str | None = None
    last_failure_at: str | None = None


def utc_now() -> str:
    """Return an SQLite-friendly UTC timestamp."""

    return datetime.now(UTC).isoformat()
