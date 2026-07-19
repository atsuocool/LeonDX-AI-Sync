from pathlib import Path

import pytest

from leondx_ai_sync.infrastructure.obsidian.markdown_reader import MarkdownReader, VaultPathError


def test_scan_returns_only_markdown_outside_obsidian_and_symlinks(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "root.md").write_text("# Root", encoding="utf-8")
    (vault / "ignore.txt").write_text("not Markdown", encoding="utf-8")

    nested = vault / "folder"
    nested.mkdir()
    (nested / "nested.md").write_text("# Nested", encoding="utf-8")
    (nested / "not-lowercase.MD").write_text("# Not selected", encoding="utf-8")

    obsidian = vault / ".obsidian"
    obsidian.mkdir()
    (obsidian / "internal.md").write_text("hidden", encoding="utf-8")

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "outside.md").write_text("outside", encoding="utf-8")
    (vault / "linked-directory").symlink_to(outside, target_is_directory=True)
    (vault / "linked-file.md").symlink_to(outside / "outside.md")

    documents = MarkdownReader(vault).scan()

    assert [document.relative_path.as_posix() for document in documents] == [
        "folder/nested.md",
        "root.md",
    ]


def test_scan_returns_a_clear_error_for_missing_vault(tmp_path: Path) -> None:
    missing = tmp_path / "missing-vault"

    with pytest.raises(VaultPathError, match="Obsidian Vaultが存在しません"):
        MarkdownReader(missing).scan()


def test_vault_symlink_is_rejected(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    linked_vault = tmp_path / "linked-vault"
    linked_vault.symlink_to(vault, target_is_directory=True)

    with pytest.raises(VaultPathError, match="symlink"):
        MarkdownReader(linked_vault).scan()


def test_get_markdown_accepts_only_safe_vault_markdown(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    markdown = vault / "folder" / "note.md"
    markdown.parent.mkdir()
    markdown.write_text("# Note", encoding="utf-8")

    document = MarkdownReader(vault).get_markdown(Path("folder/note.md"))

    assert document.absolute_path == markdown
    assert document.relative_path == Path("folder/note.md")


def test_get_markdown_rejects_vault_escape_and_obsidian(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("outside", encoding="utf-8")
    obsidian = vault / ".obsidian"
    obsidian.mkdir()
    internal = obsidian / "internal.md"
    internal.write_text("internal", encoding="utf-8")

    reader = MarkdownReader(vault)
    with pytest.raises(VaultPathError, match="外側"):
        reader.get_markdown(outside)
    with pytest.raises(VaultPathError, match=".obsidian"):
        reader.get_markdown(internal)
