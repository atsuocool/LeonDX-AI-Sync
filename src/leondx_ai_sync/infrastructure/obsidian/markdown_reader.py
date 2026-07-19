"""Safe, read-only Markdown discovery for an Obsidian Vault."""

from __future__ import annotations

import os
from pathlib import Path

from leondx_ai_sync.domain.models import MarkdownDocument


class VaultPathError(ValueError):
    """Raised when an Obsidian Vault path cannot be scanned safely."""


class MarkdownReader:
    """Discover Markdown files without following symbolic links."""

    def __init__(self, vault_path: str | Path) -> None:
        self._configured_path = Path(vault_path).expanduser()

    @property
    def vault_path(self) -> Path:
        """Return the configured Vault path."""

        return self._configured_path

    def validate(self) -> Path:
        """Validate and return the canonical Vault directory."""

        path = self._configured_path
        if path.is_symlink():
            raise VaultPathError(f"Obsidian Vaultにsymlinkは指定できません: {path}")
        if not path.exists():
            raise VaultPathError(f"Obsidian Vaultが存在しません: {path}")
        if not path.is_dir():
            raise VaultPathError(f"Obsidian Vaultがディレクトリではありません: {path}")
        try:
            return path.resolve(strict=True)
        except OSError as error:
            raise VaultPathError(f"Obsidian Vaultを解決できません: {path}") from error

    def scan(self) -> tuple[MarkdownDocument, ...]:
        """Return sorted metadata for eligible Markdown files."""

        root = self.validate()
        documents: list[MarkdownDocument] = []

        def raise_walk_error(error: OSError) -> None:
            location = error.filename or root
            raise VaultPathError(f"Obsidian Vaultを走査できません: {location}") from error

        for current_directory, directory_names, file_names in os.walk(
            root, followlinks=False, onerror=raise_walk_error
        ):
            current_path = Path(current_directory)
            directory_names[:] = sorted(
                name
                for name in directory_names
                if name != ".obsidian" and not (current_path / name).is_symlink()
            )

            for file_name in sorted(file_names):
                path = current_path / file_name
                if path.is_symlink() or path.suffix != ".md":
                    continue
                try:
                    size_bytes = path.stat().st_size
                except OSError as error:
                    relative_path = path.relative_to(root)
                    raise VaultPathError(
                        f"Markdownファイルを読み取れません: {relative_path.as_posix()}"
                    ) from error
                documents.append(
                    MarkdownDocument(
                        absolute_path=path,
                        relative_path=path.relative_to(root),
                        size_bytes=size_bytes,
                    )
                )

        return tuple(sorted(documents, key=lambda document: document.relative_path.as_posix()))
