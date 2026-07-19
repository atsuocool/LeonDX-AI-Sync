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
                if not name.startswith(".") and not (current_path / name).is_symlink()
            )

            for file_name in sorted(file_names):
                path = current_path / file_name
                if (
                    path.is_symlink()
                    or path.suffix != ".md"
                    or file_name.startswith(".")
                    or file_name.startswith("~")
                    or file_name.endswith((".tmp", ".swp", "~"))
                ):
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

    def get_markdown(self, markdown_file: str | Path) -> MarkdownDocument:
        """Validate one Markdown path and ensure it remains inside the Vault."""

        root = self.validate()
        configured_root = self._configured_path.absolute()
        candidate = Path(markdown_file).expanduser()
        if not candidate.is_absolute():
            candidate = configured_root / candidate
        candidate = candidate.absolute()

        try:
            lexical_relative_path = candidate.relative_to(configured_root)
        except ValueError as error:
            raise VaultPathError("指定されたMarkdownはObsidian Vaultの外側です") from error

        if ".obsidian" in lexical_relative_path.parts:
            raise VaultPathError(".obsidian内のファイルはアップロードできません")
        if candidate.suffix != ".md":
            raise VaultPathError("アップロード対象は拡張子が.mdのファイルだけです")

        current = configured_root
        for part in lexical_relative_path.parts:
            current /= part
            if current.is_symlink():
                raise VaultPathError(f"symlinkはアップロードできません: {lexical_relative_path}")

        if not candidate.exists():
            raise VaultPathError(f"Markdownファイルが存在しません: {lexical_relative_path}")
        if not candidate.is_file():
            raise VaultPathError(f"Markdownファイルではありません: {lexical_relative_path}")

        try:
            resolved = candidate.resolve(strict=True)
            relative_path = resolved.relative_to(root)
            size_bytes = resolved.stat().st_size
        except (OSError, ValueError) as error:
            raise VaultPathError(
                f"Markdownファイルを安全に解決できません: {lexical_relative_path}"
            ) from error

        return MarkdownDocument(
            absolute_path=resolved,
            relative_path=relative_path,
            size_bytes=size_bytes,
        )
