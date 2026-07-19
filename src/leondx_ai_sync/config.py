"""Application configuration loading with explicit source precedence."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from dotenv import dotenv_values


class ConfigError(ValueError):
    """Raised when application configuration is invalid."""


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Validated application settings.

    The API key is excluded from repr so accidental object logging does not expose it.
    """

    vault_path: Path
    open_webui_base_url: str
    open_webui_health_path: str = "/health"
    open_webui_api_key: str | None = field(default=None, repr=False)
    open_webui_knowledge_id: str | None = None


_DEFAULT_VAULT_PATH = Path("vault")
_DEFAULT_OPEN_WEBUI_BASE_URL = "http://localhost:3000"
_DEFAULT_OPEN_WEBUI_HEALTH_PATH = "/health"
_TOP_LEVEL_KEYS = {"vault", "open_webui"}
_VAULT_KEYS = {"path"}
_OPEN_WEBUI_KEYS = {"base_url", "health_path", "knowledge_id"}
_FORBIDDEN_SECRET_KEYS = {"api_key", "token", "open_webui_api_key"}


def load_config(
    config_path: str | Path = "config.toml",
    *,
    environ: Mapping[str, str] | None = None,
    env_file: str | Path | None = ".env",
) -> AppConfig:
    """Load settings in defaults -> TOML -> dotenv -> process environment order."""

    path = Path(config_path).expanduser()
    data = _load_toml(path)
    _validate_toml_shape(data)

    vault_value: str | Path = _DEFAULT_VAULT_PATH
    vault_base = Path.cwd()
    base_url = _DEFAULT_OPEN_WEBUI_BASE_URL
    health_path = _DEFAULT_OPEN_WEBUI_HEALTH_PATH
    knowledge_id: str | None = None

    vault_config = data.get("vault", {})
    open_webui_config = data.get("open_webui", {})

    if "path" in vault_config:
        vault_value = _require_string(vault_config["path"], "vault.path")
        vault_base = path.resolve(strict=False).parent
    if "base_url" in open_webui_config:
        base_url = _require_string(open_webui_config["base_url"], "open_webui.base_url")
    if "health_path" in open_webui_config:
        health_path = _require_string(open_webui_config["health_path"], "open_webui.health_path")
    if "knowledge_id" in open_webui_config:
        knowledge_id = _optional_string(
            open_webui_config["knowledge_id"], "open_webui.knowledge_id"
        )

    environment = _load_environment(environ=environ, env_file=env_file)
    if value := environment.get("LEONDX_VAULT_PATH"):
        vault_value = value
        vault_base = Path.cwd()
    if value := environment.get("LEONDX_OPEN_WEBUI_BASE_URL"):
        base_url = value
    if value := environment.get("LEONDX_OPEN_WEBUI_HEALTH_PATH"):
        health_path = value
    if value := environment.get("LEONDX_OPEN_WEBUI_KNOWLEDGE_ID"):
        knowledge_id = value.strip() or None

    api_key = environment.get("LEONDX_OPEN_WEBUI_API_KEY")
    if api_key is not None:
        api_key = api_key.strip() or None

    vault_path = Path(vault_value).expanduser()
    if not vault_path.is_absolute():
        vault_path = vault_base / vault_path
    # Keep the final path unresolved so MarkdownReader can reject a symlink Vault root.
    vault_path = vault_path.absolute()

    return AppConfig(
        vault_path=vault_path,
        open_webui_base_url=_validate_base_url(base_url),
        open_webui_health_path=_validate_health_path(health_path),
        open_webui_api_key=api_key,
        open_webui_knowledge_id=knowledge_id,
    )


def _load_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    if not path.is_file():
        raise ConfigError(f"設定ファイルが通常のファイルではありません: {path}")
    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"設定ファイルを読み込めません: {path}") from error


def _validate_toml_shape(data: dict[str, Any]) -> None:
    unknown = set(data) - _TOP_LEVEL_KEYS
    if unknown:
        raise ConfigError(f"config.tomlに未対応の項目があります: {', '.join(sorted(unknown))}")

    for section_name, allowed_keys in (
        ("vault", _VAULT_KEYS),
        ("open_webui", _OPEN_WEBUI_KEYS),
    ):
        section = data.get(section_name, {})
        if not isinstance(section, dict):
            raise ConfigError(f"[{section_name}] はTOMLテーブルで指定してください")
        secret_keys = set(section) & _FORBIDDEN_SECRET_KEYS
        if secret_keys:
            raise ConfigError(
                "APIキーはconfig.tomlへ記載できません。"
                "環境変数 LEONDX_OPEN_WEBUI_API_KEY を使用してください"
            )
        unknown_section_keys = set(section) - allowed_keys
        if unknown_section_keys:
            raise ConfigError(
                f"[{section_name}] に未対応の項目があります: "
                f"{', '.join(sorted(unknown_section_keys))}"
            )


def _load_environment(
    *, environ: Mapping[str, str] | None, env_file: str | Path | None
) -> dict[str, str]:
    values: dict[str, str] = {}
    if env_file is not None:
        dotenv_path = Path(env_file).expanduser()
        if dotenv_path.is_file():
            values.update(
                {
                    key: value
                    for key, value in dotenv_values(dotenv_path).items()
                    if value is not None
                }
            )
    values.update(dict(os.environ if environ is None else environ))
    return values


def _require_string(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{field_name} は空ではない文字列で指定してください")
    return value.strip()


def _optional_string(value: Any, field_name: str) -> str | None:
    if not isinstance(value, str):
        raise ConfigError(f"{field_name} は文字列で指定してください")
    return value.strip() or None


def _validate_base_url(value: str) -> str:
    value = _require_string(value, "open_webui.base_url").rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ConfigError("open_webui.base_url はhttpまたはhttpsの有効なURLにしてください")
    if parsed.username is not None or parsed.password is not None:
        raise ConfigError("open_webui.base_url に認証情報を含めないでください")
    if parsed.query or parsed.fragment:
        raise ConfigError("open_webui.base_url にqueryまたはfragmentは指定できません")
    return value


def _validate_health_path(value: str) -> str:
    value = _require_string(value, "open_webui.health_path")
    if not value.startswith("/") or value.startswith("//"):
        raise ConfigError("open_webui.health_path は単一の/から始めてください")
    return value
