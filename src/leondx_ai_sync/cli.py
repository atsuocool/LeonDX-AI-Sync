"""Command-line interface for the v0.1 development foundation."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from leondx_ai_sync.config import ConfigError, load_config
from leondx_ai_sync.infrastructure.obsidian.markdown_reader import MarkdownReader, VaultPathError
from leondx_ai_sync.infrastructure.open_webui.client import (
    OpenWebUIClient,
    OpenWebUIConnectionError,
)


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""

    parser = argparse.ArgumentParser(prog="leondx-ai-sync")
    subparsers = parser.add_subparsers(dest="command", required=True)

    for command, help_text in (
        ("validate-config", "設定とVaultパスを検証します"),
        ("scan", "同期せずに対象Markdownを走査します"),
        ("check-connection", "Open WebUIへの接続を確認します"),
    ):
        subparser = subparsers.add_parser(command, help=help_text)
        subparser.add_argument(
            "--config",
            type=Path,
            default=Path("config.toml"),
            help="設定ファイルのパス（既定: config.toml）",
        )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the selected CLI command."""

    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
        if args.command == "validate-config":
            MarkdownReader(config.vault_path).validate()
            print("設定は有効です。")
            print(f"Open WebUI APIキー: {'設定済み' if config.open_webui_api_key else '未設定'}")
            return 0
        if args.command == "scan":
            documents = MarkdownReader(config.vault_path).scan()
            print(f"対象Markdown: {len(documents)}件")
            for document in documents:
                print(document.relative_path.as_posix())
            return 0
        if args.command == "check-connection":
            client = OpenWebUIClient(
                config.open_webui_base_url,
                health_path=config.open_webui_health_path,
                timeout_seconds=10.0,
            )
            client.check_connection()
            print("Open WebUIへ接続できました。")
            return 0
    except (ConfigError, VaultPathError, OpenWebUIConnectionError) as error:
        print(f"エラー: {error}", file=sys.stderr)
        return 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
