from pathlib import Path

from leondx_ai_sync import cli
from leondx_ai_sync.config import AppConfig
from leondx_ai_sync.domain.models import Knowledge, KnowledgeRegistration, SyncItem, SyncStatus
from leondx_ai_sync.infrastructure.persistence.sqlite_state_store import SQLiteStateStore


class FakeOpenWebUIClient:
    def check_health(self) -> bool:
        return True

    def get_version(self) -> str:
        return "0.8.12"

    def list_knowledge(self) -> tuple[Knowledge, ...]:
        return (Knowledge(id="knowledge-1", name="Technical Notes", write_access=True),)

    def register_markdown(self, markdown_file: Path, knowledge_id: str) -> KnowledgeRegistration:
        assert markdown_file.name == "note.md"
        return KnowledgeRegistration(
            knowledge_id=knowledge_id,
            file_id="file-1",
            filename=markdown_file.name,
        )


def make_config(vault: Path) -> AppConfig:
    return AppConfig(
        vault_path=vault,
        open_webui_base_url="https://open-webui.example.test",
        open_webui_api_key="test-key",
        open_webui_knowledge_id="knowledge-1",
    )


def test_inspect_and_list_commands(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setattr(cli, "load_config", lambda path: make_config(tmp_path))
    monkeypatch.setattr(cli, "_build_client", lambda config: FakeOpenWebUIClient())

    assert cli.main(["inspect-open-webui"]) == 0
    assert "Version: 0.8.12" in capsys.readouterr().out

    assert cli.main(["list-knowledge"]) == 0
    output = capsys.readouterr().out
    assert "knowledge-1" in output
    assert "Technical Notes" in output


def test_upload_one_uses_configured_knowledge(monkeypatch, tmp_path: Path, capsys) -> None:
    markdown = tmp_path / "note.md"
    markdown.write_text("# Note", encoding="utf-8")
    monkeypatch.setattr(cli, "load_config", lambda path: make_config(tmp_path))
    monkeypatch.setattr(cli, "_build_client", lambda config: FakeOpenWebUIClient())

    assert cli.main(["upload-one", "note.md"]) == 0

    output = capsys.readouterr().out
    assert "Knowledge ID: knowledge-1" in output
    assert "File ID: file-1" in output
    assert "File: note.md" in output


def test_version(capsys) -> None:
    try:
        cli.main(["--version"])
    except SystemExit as error:
        assert error.code == 0
    assert capsys.readouterr().out.strip() == "leondx-ai-sync 0.3.0"


def test_status_separates_failed_and_duplicate(monkeypatch, tmp_path: Path, capsys) -> None:
    tmp_path.mkdir(exist_ok=True)
    config = make_config(tmp_path)
    store = SQLiteStateStore(config.state_db_path)
    store.initialize()
    for name in ("one.md", "two.md"):
        store.upsert(
            SyncItem(
                name,
                "a" * 64,
                12,
                123,
                "knowledge-1",
                None,
                SyncStatus.DUPLICATE_CONTENT,
            )
        )
    monkeypatch.setattr(cli, "load_config", lambda path: config)

    assert cli.main(["status"]) == 0
    output = capsys.readouterr().out
    assert "Failed: 0" in output
    assert "Duplicate: 2" in output
