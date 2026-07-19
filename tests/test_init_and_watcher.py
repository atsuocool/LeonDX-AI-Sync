import sys
from pathlib import Path

import pytest

from leondx_ai_sync.application.init_service import InitService
from leondx_ai_sync.config import ConfigError
from leondx_ai_sync.infrastructure.obsidian.watcher import DebouncedEventHandler, is_watch_candidate


def test_init_discovers_macos_vaults_and_never_writes_api_key(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    root = tmp_path / "Library/Mobile Documents/iCloud~md~obsidian/Documents"
    (root / "Vault A").mkdir(parents=True)
    service = InitService()
    assert service.discover_vaults(tmp_path) == (root / "Vault A",)
    destination = tmp_path / "config.toml"
    service.write_config(
        destination,
        vault=root / "Vault A",
        base_url="http://localhost:3000",
        knowledge_id="knowledge-1",
    )
    content = destination.read_text(encoding="utf-8")
    assert "knowledge-1" in content
    assert "api_key" not in content
    with pytest.raises(ConfigError):
        service.write_config(
            destination,
            vault=root / "Vault A",
            base_url="http://localhost:3000",
            knowledge_id=None,
        )


def test_watch_filter_and_debounce(tmp_path: Path) -> None:
    assert is_watch_candidate(tmp_path / "note.md")
    assert not is_watch_candidate(tmp_path / ".obsidian" / "note.md")
    assert not is_watch_candidate(tmp_path / "note.txt")
    received: list[tuple[Path, ...]] = []
    handler = DebouncedEventHandler(received.append, 10)
    handler._paths.update({tmp_path / "a.md", tmp_path / "b.md"})
    handler.flush()
    assert received == [(tmp_path / "a.md", tmp_path / "b.md")]
