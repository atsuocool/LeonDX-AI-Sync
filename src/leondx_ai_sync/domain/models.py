"""Domain models that do not depend on external services."""

from dataclasses import dataclass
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
