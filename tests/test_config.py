from pathlib import Path

import pytest

from leondx_ai_sync.config import ConfigError, load_config


def test_environment_overrides_toml_and_defaults(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[vault]
path = "vault-from-toml"

[open_webui]
base_url = "http://toml.example.test:3000"
knowledge_id = "toml-knowledge"
""".strip(),
        encoding="utf-8",
    )

    config = load_config(
        config_path,
        environ={
            "LEONDX_VAULT_PATH": str(tmp_path / "vault-from-environment"),
            "LEONDX_OPEN_WEBUI_BASE_URL": "https://environment.example.test",
            "LEONDX_OPEN_WEBUI_API_KEY": "test-secret-value",
            "LEONDX_OPEN_WEBUI_KNOWLEDGE_ID": "environment-knowledge",
        },
        env_file=None,
    )

    assert config.vault_path == tmp_path / "vault-from-environment"
    assert config.open_webui_base_url == "https://environment.example.test"
    assert config.open_webui_health_path == "/health"
    assert config.open_webui_api_key == "test-secret-value"
    assert config.open_webui_knowledge_id == "environment-knowledge"
    assert "test-secret-value" not in repr(config)


def test_relative_vault_path_is_resolved_from_config_directory(tmp_path: Path) -> None:
    config_path = tmp_path / "settings" / "config.toml"
    config_path.parent.mkdir()
    config_path.write_text('[vault]\npath = "notes"\n', encoding="utf-8")

    config = load_config(config_path, environ={}, env_file=None)

    assert config.vault_path == config_path.parent / "notes"


def test_api_key_in_toml_is_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text('[open_webui]\napi_key = "must-not-be-accepted"\n', encoding="utf-8")

    with pytest.raises(ConfigError, match="LEONDX_OPEN_WEBUI_API_KEY") as error:
        load_config(config_path, environ={}, env_file=None)

    assert "must-not-be-accepted" not in str(error.value)


def test_v02_config_remains_compatible_and_v03_environment_overrides(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[vault]
path = "vault"
[open_webui]
base_url = "http://localhost:3000"
knowledge_id = "default-id"
processing_timeout_seconds = 70
[sync]
root = "AI"
state_db = ".state/sync.db"
max_retries = 2
[knowledge_mapping]
"Group" = "group-id"
"Group/Nested" = "nested-id"
""".strip(),
        encoding="utf-8",
    )
    config = load_config(
        config_path,
        environ={
            "LEONDX_SYNC_ROOT": "Override",
            "LEONDX_STATE_DB": ".state/override.db",
            "LEONDX_PROCESSING_TIMEOUT_SECONDS": "80",
            "LEONDX_MAX_RETRIES": "4",
        },
        env_file=None,
    )
    assert config.sync_root.as_posix() == "Override"
    assert config.state_db.as_posix() == ".state/override.db"
    assert config.processing_timeout_seconds == 80
    assert config.max_retries == 4
    assert config.resolve_knowledge("Group/Nested/note.md") == "nested-id"
    assert config.resolve_knowledge("group/note.md") == "default-id"


def test_sync_paths_reject_traversal(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text('[sync]\nroot = "../outside"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="相対POSIX"):
        load_config(config_path, environ={}, env_file=None)
