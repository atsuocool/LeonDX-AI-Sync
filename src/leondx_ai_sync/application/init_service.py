"""Safe first-run configuration helpers."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from leondx_ai_sync.config import ConfigError


class InitService:
    def discover_vaults(self, home: Path | None = None) -> tuple[Path, ...]:
        if sys.platform != "darwin":
            return ()
        root = (home or Path.home()) / "Library/Mobile Documents/iCloud~md~obsidian/Documents"
        if not root.is_dir() or root.is_symlink():
            return ()
        return tuple(
            sorted(
                (path for path in root.iterdir() if path.is_dir() and not path.is_symlink()),
                key=lambda path: path.name.casefold(),
            )
        )

    def validate_vault(self, path: Path) -> Path:
        expanded = path.expanduser().absolute()
        if expanded.is_symlink():
            raise ConfigError("Vaultルートにsymlinkは指定できません")
        if not expanded.is_dir():
            raise ConfigError("指定されたVaultが存在するディレクトリではありません")
        return expanded

    def write_config(
        self,
        destination: Path,
        *,
        vault: Path,
        base_url: str,
        knowledge_id: str | None,
        overwrite: bool = False,
    ) -> None:
        if destination.exists() and not overwrite:
            raise ConfigError("既存config.tomlは上書きしません")
        destination.parent.mkdir(parents=True, exist_ok=True)
        knowledge = knowledge_id or ""
        content = (
            "[vault]\n"
            f'path = "{self._toml_string(str(vault))}"\n\n'
            "[open_webui]\n"
            f'base_url = "{self._toml_string(base_url)}"\n'
            'health_path = "/health"\n'
            f'knowledge_id = "{self._toml_string(knowledge)}"\n'
            "timeout_seconds = 10\n"
            "processing_timeout_seconds = 60\n\n"
            "[sync]\n"
            'root = "20_AI_Knowledge"\n'
            'state_db = ".leondx-ai-sync/state.db"\n'
            "max_file_size_mb = 5\n"
            "sync_deletions = false\n"
            "debounce_seconds = 2\n"
            "max_retries = 3\n"
            "retry_base_seconds = 1\n"
            "deletion_max_count = 20\n"
            "deletion_max_ratio = 0.25\n"
        )
        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{destination.name}.", dir=destination.parent, text=True
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, destination)
        except Exception:
            Path(temporary).unlink(missing_ok=True)
            raise

    @staticmethod
    def _toml_string(value: str) -> str:
        return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
