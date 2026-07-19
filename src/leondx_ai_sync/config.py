"""Configuration loading with defaults -> TOML -> dotenv -> environment precedence."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

from dotenv import dotenv_values


class ConfigError(ValueError):
    """Raised when application configuration is invalid."""


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Validated settings; the API key is deliberately excluded from repr."""

    vault_path: Path
    open_webui_base_url: str
    open_webui_health_path: str = "/health"
    open_webui_api_key: str | None = field(default=None, repr=False)
    open_webui_knowledge_id: str | None = None
    timeout_seconds: float = 10.0
    processing_timeout_seconds: float = 60.0
    sync_root: PurePosixPath = PurePosixPath("20_AI_Knowledge")
    state_db: PurePosixPath = PurePosixPath(".leondx-ai-sync/state.db")
    max_file_size_mb: float = 5.0
    sync_deletions: bool = False
    debounce_seconds: float = 2.0
    max_retries: int = 3
    retry_base_seconds: float = 1.0
    deletion_max_count: int = 20
    deletion_max_ratio: float = 0.25
    knowledge_mapping: tuple[tuple[str, str], ...] = ()
    log_level: str = "INFO"
    log_file: Path | None = None

    @property
    def sync_root_path(self) -> Path:
        return self.vault_path.joinpath(*self.sync_root.parts)

    @property
    def state_db_path(self) -> Path:
        return self.vault_path.joinpath(*self.state_db.parts)

    def validate_state_db_location(self) -> Path:
        """Reject symlink traversal before SQLite creates or opens local state."""

        current = self.vault_path
        for part in self.state_db.parts:
            current /= part
            if current.is_symlink():
                raise ConfigError("sync.state_dbはsymlink経由では使用できません")
        return current

    def resolve_knowledge(self, relative_sync_path: str) -> str | None:
        """Resolve a case-sensitive longest POSIX path-prefix mapping."""

        value = PurePosixPath(relative_sync_path).as_posix().lstrip("/")
        matches = [
            (prefix, knowledge_id)
            for prefix, knowledge_id in self.knowledge_mapping
            if value == prefix or value.startswith(f"{prefix}/")
        ]
        if matches:
            return max(matches, key=lambda item: len(item[0]))[1]
        return self.open_webui_knowledge_id


_TOP_LEVEL_KEYS = {"vault", "open_webui", "sync", "knowledge_mapping", "logging"}
_SECTIONS = {
    "vault": {"path"},
    "open_webui": {
        "base_url",
        "health_path",
        "knowledge_id",
        "timeout_seconds",
        "processing_timeout_seconds",
    },
    "sync": {
        "root",
        "state_db",
        "max_file_size_mb",
        "sync_deletions",
        "debounce_seconds",
        "max_retries",
        "retry_base_seconds",
        "deletion_max_count",
        "deletion_max_ratio",
    },
    "logging": {"level", "file"},
}
_FORBIDDEN_SECRET_KEYS = {"api_key", "token", "open_webui_api_key", "authorization"}


def load_config(
    config_path: str | Path = "config.toml",
    *,
    environ: Mapping[str, str] | None = None,
    env_file: str | Path | None = ".env",
) -> AppConfig:
    path = Path(config_path).expanduser()
    data = _load_toml(path)
    _validate_toml_shape(data)
    vault = data.get("vault", {})
    webui = data.get("open_webui", {})
    sync = data.get("sync", {})
    logging_data = data.get("logging", {})

    vault_value = _string(vault.get("path", "vault"), "vault.path")
    vault_base = path.resolve(strict=False).parent if "path" in vault else Path.cwd()
    values: dict[str, Any] = {
        "base_url": webui.get("base_url", "http://localhost:3000"),
        "health_path": webui.get("health_path", "/health"),
        "knowledge_id": webui.get("knowledge_id"),
        "timeout_seconds": webui.get("timeout_seconds", 10),
        "processing_timeout_seconds": webui.get("processing_timeout_seconds", 60),
        "sync_root": sync.get("root", "20_AI_Knowledge"),
        "state_db": sync.get("state_db", ".leondx-ai-sync/state.db"),
        "max_file_size_mb": sync.get("max_file_size_mb", 5),
        "sync_deletions": sync.get("sync_deletions", False),
        "debounce_seconds": sync.get("debounce_seconds", 2),
        "max_retries": sync.get("max_retries", 3),
        "retry_base_seconds": sync.get("retry_base_seconds", 1),
        "deletion_max_count": sync.get("deletion_max_count", 20),
        "deletion_max_ratio": sync.get("deletion_max_ratio", 0.25),
        "log_level": logging_data.get("level", "INFO"),
        "log_file": logging_data.get("file"),
    }

    environment = _load_environment(environ=environ, env_file=env_file)
    overrides = {
        "LEONDX_OPEN_WEBUI_BASE_URL": "base_url",
        "LEONDX_OPEN_WEBUI_HEALTH_PATH": "health_path",
        "LEONDX_OPEN_WEBUI_KNOWLEDGE_ID": "knowledge_id",
        "LEONDX_SYNC_ROOT": "sync_root",
        "LEONDX_STATE_DB": "state_db",
        "LEONDX_PROCESSING_TIMEOUT_SECONDS": "processing_timeout_seconds",
        "LEONDX_MAX_RETRIES": "max_retries",
    }
    for variable, key in overrides.items():
        if variable in environment and environment[variable].strip():
            values[key] = environment[variable].strip()
    if environment.get("LEONDX_VAULT_PATH", "").strip():
        vault_value = environment["LEONDX_VAULT_PATH"].strip()
        vault_base = Path.cwd()

    vault_path = Path(vault_value).expanduser()
    if not vault_path.is_absolute():
        vault_path = vault_base / vault_path
    mapping_data = data.get("knowledge_mapping", {})
    mapping = tuple(
        sorted(
            (
                (
                    _safe_relative_posix(key, f"knowledge_mapping.{key}"),
                    _string(value, f"knowledge_mapping.{key}"),
                )
                for key, value in mapping_data.items()
            ),
            key=lambda item: item[0],
        )
    )
    log_file = values["log_file"]
    return AppConfig(
        vault_path=vault_path.absolute(),
        open_webui_base_url=_base_url(values["base_url"]),
        open_webui_health_path=_health_path(values["health_path"]),
        open_webui_api_key=_optional(environment.get("LEONDX_OPEN_WEBUI_API_KEY")),
        open_webui_knowledge_id=_optional(values["knowledge_id"]),
        timeout_seconds=_positive_float(values["timeout_seconds"], "open_webui.timeout_seconds"),
        processing_timeout_seconds=_positive_float(
            values["processing_timeout_seconds"], "open_webui.processing_timeout_seconds"
        ),
        sync_root=PurePosixPath(_safe_relative_posix(values["sync_root"], "sync.root")),
        state_db=PurePosixPath(_safe_relative_posix(values["state_db"], "sync.state_db")),
        max_file_size_mb=_positive_float(values["max_file_size_mb"], "sync.max_file_size_mb"),
        sync_deletions=_boolean(values["sync_deletions"], "sync.sync_deletions"),
        debounce_seconds=_nonnegative_float(values["debounce_seconds"], "sync.debounce_seconds"),
        max_retries=_nonnegative_int(values["max_retries"], "sync.max_retries"),
        retry_base_seconds=_nonnegative_float(
            values["retry_base_seconds"], "sync.retry_base_seconds"
        ),
        deletion_max_count=_positive_int(values["deletion_max_count"], "sync.deletion_max_count"),
        deletion_max_ratio=_ratio(values["deletion_max_ratio"], "sync.deletion_max_ratio"),
        knowledge_mapping=mapping,
        log_level=_log_level(values["log_level"]),
        log_file=Path(log_file).expanduser()
        if isinstance(log_file, str) and log_file.strip()
        else None,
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
    for section_name, allowed in _SECTIONS.items():
        section = data.get(section_name, {})
        if not isinstance(section, dict):
            raise ConfigError(f"[{section_name}] はTOMLテーブルで指定してください")
        if set(section) & _FORBIDDEN_SECRET_KEYS:
            raise ConfigError(
                "APIキーはconfig.tomlへ記載できません。"
                "環境変数 LEONDX_OPEN_WEBUI_API_KEY を使用してください"
            )
        extra = set(section) - allowed
        if extra:
            raise ConfigError(
                f"[{section_name}] に未対応の項目があります: {', '.join(sorted(extra))}"
            )
    mapping = data.get("knowledge_mapping", {})
    if not isinstance(mapping, dict):
        raise ConfigError("[knowledge_mapping] はTOMLテーブルで指定してください")
    if set(mapping) & _FORBIDDEN_SECRET_KEYS:
        raise ConfigError("APIキーはconfig.tomlへ記載できません")


def _load_environment(
    *, environ: Mapping[str, str] | None, env_file: str | Path | None
) -> dict[str, str]:
    values: dict[str, str] = {}
    if env_file is not None and Path(env_file).expanduser().is_file():
        values.update(
            {
                key: value
                for key, value in dotenv_values(Path(env_file).expanduser()).items()
                if value is not None
            }
        )
    values.update(dict(os.environ if environ is None else environ))
    return values


def _string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{name} は空ではない文字列で指定してください")
    return value.strip()


def _optional(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError("文字列で指定してください")
    return value.strip() or None


def _safe_relative_posix(value: Any, name: str) -> str:
    raw = _string(value, name).replace("\\", "/")
    path = PurePosixPath(raw)
    if (
        path.is_absolute()
        or raw.startswith("/")
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise ConfigError(f"{name} は安全な相対POSIXパスで指定してください")
    return path.as_posix().rstrip("/")


def _positive_float(value: Any, name: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise ConfigError(f"{name} は正の数で指定してください") from error
    if result <= 0:
        raise ConfigError(f"{name} は正の数で指定してください")
    return result


def _nonnegative_float(value: Any, name: str) -> float:
    result = _positive_float(value, name) if value != 0 and value != "0" else 0.0
    if result < 0:
        raise ConfigError(f"{name} は0以上で指定してください")
    return result


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ConfigError(f"{name} は正の整数で指定してください")
    try:
        result = int(value)
    except (TypeError, ValueError) as error:
        raise ConfigError(f"{name} は正の整数で指定してください") from error
    if result <= 0:
        raise ConfigError(f"{name} は正の整数で指定してください")
    return result


def _nonnegative_int(value: Any, name: str) -> int:
    if value in {0, "0"}:
        return 0
    return _positive_int(value, name)


def _boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{name} はtrueまたはfalseで指定してください")
    return value


def _ratio(value: Any, name: str) -> float:
    result = _positive_float(value, name)
    if result > 1:
        raise ConfigError(f"{name} は0より大きく1以下で指定してください")
    return result


def _base_url(value: Any) -> str:
    raw = _string(value, "open_webui.base_url").rstrip("/")
    parsed = urlparse(raw)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ConfigError(
            "open_webui.base_url は認証情報を含まない有効なhttp/https URLにしてください"
        )
    return raw


def _health_path(value: Any) -> str:
    raw = _string(value, "open_webui.health_path")
    if not raw.startswith("/") or raw.startswith("//"):
        raise ConfigError("open_webui.health_path は単一の/から始めてください")
    return raw


def _log_level(value: Any) -> str:
    level = _string(value, "logging.level").upper()
    if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ConfigError("logging.level が無効です")
    return level
