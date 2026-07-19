"""Command-line interface for LeonDX AI Sync."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from leondx_ai_sync import __version__
from leondx_ai_sync.application.init_service import InitService
from leondx_ai_sync.application.sync_service import SyncService
from leondx_ai_sync.config import AppConfig, ConfigError, load_config
from leondx_ai_sync.domain.errors import DeletionSafetyError, StateStoreError, SyncError
from leondx_ai_sync.domain.models import SyncResult
from leondx_ai_sync.infrastructure.obsidian.markdown_reader import MarkdownReader, VaultPathError
from leondx_ai_sync.infrastructure.obsidian.watcher import VaultWatcher
from leondx_ai_sync.infrastructure.open_webui.client import OpenWebUIAPIError, OpenWebUIClient
from leondx_ai_sync.infrastructure.open_webui.knowledge_repository import (
    OpenWebUIKnowledgeRepository,
)
from leondx_ai_sync.infrastructure.persistence.sqlite_state_store import SQLiteStateStore
from leondx_ai_sync.logging_config import configure_logging


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="leondx-ai-sync")
    parser.add_argument("--version", action="version", version=f"leondx-ai-sync {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command, help_text in (
        ("validate-config", "設定とVaultパスを検証します"),
        ("scan", "同期せずに対象Markdownを走査します"),
        ("check-connection", "Open WebUIへの接続を確認します"),
        ("inspect-open-webui", "Open WebUIのhealthとversionを確認します"),
        ("list-knowledge", "利用可能なKnowledge一覧を表示します"),
    ):
        child = subparsers.add_parser(command, help=help_text)
        _add_config_argument(child)

    upload = subparsers.add_parser("upload-one", help="Markdown 1件を手動登録します")
    upload.add_argument("markdown_file", type=Path)
    upload.add_argument("--knowledge-id")
    _add_config_argument(upload)

    init = subparsers.add_parser("init", help="初回設定を安全に作成します")
    _add_config_argument(init)
    init.add_argument("--vault-path", type=Path)
    init.add_argument("--base-url")
    init.add_argument("--knowledge-id")
    init.add_argument("--force", action="store_true")

    sync = subparsers.add_parser("sync", help="Markdownを差分同期します")
    _add_config_argument(sync)
    sync.add_argument("--dry-run", action="store_true")
    sync.add_argument("--full", action="store_true")
    sync.add_argument("--path", type=Path)
    sync.add_argument("--knowledge-id")
    sync.add_argument("--retry-failed", action="store_true")
    sync.add_argument("--json", action="store_true")
    sync.add_argument("--confirm-deletions", action="store_true")

    watch = subparsers.add_parser("watch", help="sync rootの変更を監視します")
    _add_config_argument(watch)
    watch.add_argument("--no-initial-sync", action="store_true")
    watch.add_argument("--confirm-deletions", action="store_true")

    status = subparsers.add_parser("status", help="同期状態を表示します")
    _add_config_argument(status)
    status.add_argument("--json", action="store_true")
    status.add_argument("--failed", action="store_true")
    status.add_argument("--deleted", action="store_true")
    return parser


def _add_config_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", type=Path, default=Path("config.toml"))


def _build_client(config: AppConfig) -> OpenWebUIClient:
    return OpenWebUIClient(
        config.open_webui_base_url,
        api_key=config.open_webui_api_key,
        health_path=config.open_webui_health_path,
        timeout_seconds=config.timeout_seconds,
        processing_timeout_seconds=config.processing_timeout_seconds,
        max_retries=config.max_retries,
        retry_base_seconds=config.retry_base_seconds,
    )


def _build_sync_service(config: AppConfig) -> SyncService:
    return SyncService(
        config,
        SQLiteStateStore(config.state_db_path),
        OpenWebUIKnowledgeRepository(_build_client(config)),
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            return _run_init(args)
        config = load_config(args.config)
        configure_logging(
            config.log_level, api_key=config.open_webui_api_key, log_file=config.log_file
        )
        if args.command == "validate-config":
            MarkdownReader(config.vault_path).validate()
            print("設定は有効です。")
            print(f"Open WebUI APIキー: {'設定済み' if config.open_webui_api_key else '未設定'}")
            print(f"対象Knowledge: {config.open_webui_knowledge_id or '未設定'}")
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
            print("Health: OK")
            print(f"Version: {client.get_version()}")
            print(f"APIキー: {'設定済み' if config.open_webui_api_key else '未設定'}")
            return 0
        if args.command == "list-knowledge":
            items = _build_client(config).list_knowledge()
            print(f"Knowledge: {len(items)}件")
            for item in items:
                access = "write" if item.write_access is not False else "read-only"
                print(f"{item.id}\t{item.name}\t{access}")
            return 0
        if args.command == "upload-one":
            return _run_upload_one(args, config)
        if args.command == "sync":
            result = _build_sync_service(config).run(
                dry_run=args.dry_run,
                full=args.full,
                selected_path=args.path,
                knowledge_override=args.knowledge_id,
                retry_failed=args.retry_failed,
                confirm_deletions=args.confirm_deletions,
            )
            _print_sync_result(result, as_json=args.json, dry_run=args.dry_run)
            return 1 if result.failed else 0
        if args.command == "status":
            return _run_status(args, config)
        if args.command == "watch":
            return _run_watch(args, config)
    except (ConfigError, VaultPathError, DeletionSafetyError) as error:
        print(f"設定エラー: {error}", file=sys.stderr)
        return 2
    except OpenWebUIAPIError as error:
        print(f"接続エラー: {error}", file=sys.stderr)
        return 3
    except StateStoreError as error:
        print(f"状態DBエラー: {error}", file=sys.stderr)
        return 4
    except SyncError as error:
        print(f"同期エラー: {error}", file=sys.stderr)
        return 1
    return 1


def _run_upload_one(args, config: AppConfig) -> int:
    knowledge_id = args.knowledge_id or config.open_webui_knowledge_id
    if not knowledge_id:
        raise ConfigError("登録先Knowledge IDを設定または--knowledge-idで指定してください")
    document = MarkdownReader(config.vault_path).get_markdown(args.markdown_file)
    result = _build_client(config).register_markdown(document.absolute_path, knowledge_id.strip())
    print("MarkdownをKnowledgeへ登録しました。")
    print(f"Knowledge ID: {result.knowledge_id}")
    print(f"File ID: {result.file_id}")
    print(f"File: {document.relative_path.as_posix()}")
    return 0


def _run_init(args) -> int:
    service = InitService()
    interactive = sys.stdin.isatty()
    overwrite = args.force
    if args.config.exists() and not overwrite:
        if not interactive:
            raise ConfigError("非対話環境では既存config.tomlを上書きしません。--forceが必要です")
        overwrite = input("既存config.tomlを上書きしますか? [y/N]: ").strip().lower() == "y"
        if not overwrite:
            raise ConfigError("既存config.tomlを保護しました")

    vault = args.vault_path
    if vault is None and interactive:
        candidates = service.discover_vaults()
        for index, candidate in enumerate(candidates, start=1):
            print(f"{index}: {candidate.name}")
        answer = input("Vault番号またはパス: ").strip()
        if answer.isdigit() and 1 <= int(answer) <= len(candidates):
            vault = candidates[int(answer) - 1]
        else:
            vault = Path(answer)
    if vault is None:
        raise ConfigError("非対話環境では--vault-pathを指定してください")
    vault = service.validate_vault(vault)
    base_url = args.base_url or "http://localhost:3000"
    knowledge_id = args.knowledge_id
    api_key = load_config(args.config, environ=None).open_webui_api_key
    if interactive and args.base_url is None:
        base_url = (
            input("Open WebUI URL [http://localhost:3000]: ").strip() or "http://localhost:3000"
        )
    if api_key and not knowledge_id:
        temporary = AppConfig(
            vault_path=vault,
            open_webui_base_url=base_url,
            open_webui_api_key=api_key,
        )
        choices = _build_client(temporary).list_knowledge()
        if interactive:
            for index, item in enumerate(choices, start=1):
                print(f"{index}: {item.name} ({item.id})")
            answer = input("Knowledge番号（空欄で未設定）: ").strip()
            if answer.isdigit() and 1 <= int(answer) <= len(choices):
                knowledge_id = choices[int(answer) - 1].id
    service.write_config(
        args.config,
        vault=vault,
        base_url=base_url,
        knowledge_id=knowledge_id,
        overwrite=overwrite,
    )
    validated = load_config(args.config)
    MarkdownReader(validated.vault_path).validate()
    print(f"設定ファイルを作成しました: {args.config}")
    if validated.open_webui_api_key:
        _build_client(validated).check_health()
        print("設定検証と接続確認に成功しました。")
    else:
        print("次に環境変数 LEONDX_OPEN_WEBUI_API_KEY を設定してください。")
    return 0


def _run_status(args, config: AppConfig) -> int:
    MarkdownReader(config.vault_path).validate()
    config.validate_state_db_location()
    store = SQLiteStateStore(config.state_db_path)
    store.initialize()
    counts = store.counts()
    details = ()
    if args.failed:
        details = store.list_by_status("failed")
    elif args.deleted:
        details = store.list_by_status("deleted_local")
    payload = {
        "version": __version__,
        "vault": str(config.vault_path),
        "sync_root": config.sync_root.as_posix(),
        "open_webui_url": config.open_webui_base_url,
        "api_key_configured": bool(config.open_webui_api_key),
        "default_knowledge_configured": bool(config.open_webui_knowledge_id),
        "knowledge_mapping_count": len(config.knowledge_mapping),
        "state_db": str(config.state_db_path),
        "synced": counts.synced,
        "pending": counts.pending,
        "failed": counts.failed,
        "duplicate": counts.duplicate_content,
        "deleted_local": counts.deleted_local,
        "last_success_at": counts.last_success_at,
        "last_failure_at": counts.last_failure_at,
        "items": [
            {
                "path": item.relative_path,
                "error_type": item.last_error_type,
                "last_attempted_at": item.last_attempted_at,
            }
            for item in details
        ],
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    else:
        labels = {
            "synced": "Synced",
            "pending": "Pending",
            "failed": "Failed",
            "duplicate": "Duplicate",
            "deleted_local": "Deleted local",
        }
        for key, value in payload.items():
            if key != "items":
                print(f"{labels.get(key, key)}: {value}")
        for item in payload["items"]:
            print(f"{item['path']}\t{item['error_type']}\t{item['last_attempted_at']}")
    return 0


def _run_watch(args, config: AppConfig) -> int:
    service = _build_sync_service(config)
    MarkdownReader(config.sync_root_path).validate()
    if not args.no_initial_sync:
        _print_sync_result(
            service.run(confirm_deletions=args.confirm_deletions), as_json=False, dry_run=False
        )

    def consume(paths: tuple[Path, ...]) -> None:
        try:
            if any(not path.exists() for path in paths):
                result = service.run(confirm_deletions=args.confirm_deletions)
            else:
                result = SyncResult()
                for path in paths:
                    partial = service.run(
                        selected_path=path, confirm_deletions=args.confirm_deletions
                    )
                    for name in (
                        "created",
                        "updated",
                        "moved",
                        "unchanged",
                        "skipped",
                        "failed",
                        "duplicate_content",
                        "deleted_local",
                        "remote_deleted",
                    ):
                        setattr(result, name, getattr(result, name) + getattr(partial, name))
                    result.actions.extend(partial.actions)
            _print_sync_result(result, as_json=False, dry_run=False)
        except (
            Exception
        ) as error:  # keep the watcher alive; only sanitized error classes are printed
            print(f"監視同期に失敗しました: {type(error).__name__}", file=sys.stderr)

    watcher = VaultWatcher(config.sync_root_path, consume, config.debounce_seconds)
    print("監視を開始しました。Ctrl+Cで終了します。")
    watcher.start()
    watcher.wait()
    print("監視を終了しました。")
    return 0


def _print_sync_result(result: SyncResult, *, as_json: bool, dry_run: bool) -> None:
    payload = {
        "created": result.created,
        "updated": result.updated,
        "moved": result.moved,
        "unchanged": result.unchanged,
        "skipped": result.skipped,
        "failed": result.failed,
        "duplicate": result.duplicate_content,
        "deleted_local": result.deleted_local,
        "remote_deleted": result.remote_deleted,
        "dry_run": dry_run,
        "actions": result.actions,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        return
    print("Sync dry-run" if dry_run else "Sync completed")
    for label, key in (
        ("Created", "created"),
        ("Updated", "updated"),
        ("Moved", "moved"),
        ("Unchanged", "unchanged"),
        ("Skipped", "skipped"),
        ("Failed", "failed"),
        ("Duplicate", "duplicate"),
        ("Deleted local", "deleted_local"),
        ("Remote deleted", "remote_deleted"),
    ):
        print(f"{label}: {payload[key]}")
    for action in result.actions:
        print(f"{action['action']}\t{action['status']}\t{action['path']}")


if __name__ == "__main__":
    raise SystemExit(main())
