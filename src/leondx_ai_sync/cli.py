"""Command-line interface for LeonDX AI Sync v0.2."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from leondx_ai_sync.config import AppConfig, ConfigError, load_config
from leondx_ai_sync.infrastructure.obsidian.markdown_reader import MarkdownReader, VaultPathError
from leondx_ai_sync.infrastructure.open_webui.client import OpenWebUIAPIError, OpenWebUIClient


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""

    parser = argparse.ArgumentParser(prog="leondx-ai-sync")
    subparsers = parser.add_subparsers(dest="command", required=True)

    for command, help_text in (
        ("validate-config", "設定とVaultパスを検証します"),
        ("scan", "同期せずに対象Markdownを走査します"),
        ("check-connection", "Open WebUIへの接続を確認します"),
        ("inspect-open-webui", "Open WebUIのhealthとversionを確認します"),
        ("list-knowledge", "利用可能なKnowledge一覧を表示します"),
    ):
        subparser = subparsers.add_parser(command, help=help_text)
        _add_config_argument(subparser)

    upload_parser = subparsers.add_parser(
        "upload-one", help="Markdown 1件を指定Knowledgeへ手動登録します"
    )
    upload_parser.add_argument(
        "markdown_file",
        type=Path,
        help="Vault内のMarkdown相対パス、またはVault内ファイルの絶対パス",
    )
    upload_parser.add_argument(
        "--knowledge-id",
        help="登録先Knowledge ID（設定ファイルまたは環境変数より優先）",
    )
    _add_config_argument(upload_parser)
    return parser


def _add_config_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config.toml"),
        help="設定ファイルのパス（既定: config.toml）",
    )


def _build_client(config: AppConfig) -> OpenWebUIClient:
    return OpenWebUIClient(
        config.open_webui_base_url,
        api_key=config.open_webui_api_key,
        health_path=config.open_webui_health_path,
        timeout_seconds=10.0,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the selected CLI command."""

    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
        if args.command == "validate-config":
            MarkdownReader(config.vault_path).validate()
            print("設定は有効です。")
            print(f"Open WebUI APIキー: {'設定済み' if config.open_webui_api_key else '未設定'}")
            print(
                "対象Knowledge: "
                f"{config.open_webui_knowledge_id if config.open_webui_knowledge_id else '未設定'}"
            )
            return 0
        if args.command == "scan":
            documents = MarkdownReader(config.vault_path).scan()
            print(f"対象Markdown: {len(documents)}件")
            for document in documents:
                print(document.relative_path.as_posix())
            return 0
        if args.command == "check-connection":
            _build_client(config).check_connection()
            print("Open WebUIへ接続できました。")
            return 0
        if args.command == "inspect-open-webui":
            client = _build_client(config)
            client.check_health()
            version = client.get_version()
            print("Health: OK")
            print(f"Version: {version}")
            print(f"APIキー: {'設定済み' if config.open_webui_api_key else '未設定'}")
            return 0
        if args.command == "list-knowledge":
            knowledge_items = _build_client(config).list_knowledge()
            print(f"Knowledge: {len(knowledge_items)}件")
            for knowledge in knowledge_items:
                access = "write" if knowledge.write_access is not False else "read-only"
                print(f"{knowledge.id}\t{knowledge.name}\t{access}")
            return 0
        if args.command == "upload-one":
            knowledge_id = args.knowledge_id or config.open_webui_knowledge_id
            if not knowledge_id:
                raise ConfigError(
                    "登録先Knowledge IDを[open_webui].knowledge_id、"
                    "LEONDX_OPEN_WEBUI_KNOWLEDGE_ID、または--knowledge-idで指定してください"
                )
            document = MarkdownReader(config.vault_path).get_markdown(args.markdown_file)
            result = _build_client(config).register_markdown(
                document.absolute_path, knowledge_id.strip()
            )
            print("MarkdownをKnowledgeへ登録しました。")
            print(f"Knowledge ID: {result.knowledge_id}")
            print(f"File ID: {result.file_id}")
            print(f"File: {document.relative_path.as_posix()}")
            return 0
    except (ConfigError, VaultPathError, OpenWebUIAPIError) as error:
        print(f"エラー: {error}", file=sys.stderr)
        return 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
