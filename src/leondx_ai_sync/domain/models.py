"""Domain models that do not depend on external services."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class MarkdownDocument:
    """Metadata for one Markdown document discovered in an Obsidian Vault."""

    absolute_path: Path
    relative_path: Path
    size_bytes: int
