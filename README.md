# LeonDX AI Sync

Obsidian Vault内のMarkdownをOpen WebUI Knowledgeへ安全に差分同期するPython 3.12向けCLIです。

v0.3ではv0.2の手動アップロードを維持し、SHA-256差分判定、SQLite状態管理、フォルダ別Knowledge割り当て、watchdog監視、retry/backoff、安全な削除確認を追加しました。v0.2の手動アップロードはOpen WebUI v0.10.2の実環境で確認済みですが、v0.3の更新・移動・削除・監視フローは実環境での追加確認が必要です。

LeonDX AI Sync is an open-source CLI that synchronizes Obsidian Markdown knowledge into Open WebUI Knowledge with incremental synchronization, SHA-256 change detection, and SQLite-based state management.

## セットアップ

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
cp config.example.toml config.toml
cp .env.example .env
```

対話環境では初期設定を支援できます。

```bash
leondx-ai-sync init
```

macOSでは`~/Library/Mobile Documents/iCloud~md~obsidian/Documents`からVault候補を探します。既存`config.toml`は確認なしに上書きしません。非対話環境では`--vault-path`を指定し、上書きが必要な場合だけ`--force`を付けてください。

```bash
leondx-ai-sync init --vault-path /path/to/vault --knowledge-id KNOWLEDGE_ID
export LEONDX_OPEN_WEBUI_API_KEY='...'
```

APIキーは`config.toml`へ書かず、`LEONDX_OPEN_WEBUI_API_KEY`だけで渡します。

## 推奨フォルダとKnowledge mapping

```text
20_AI_Knowledge/
  Salesforce/
  HubSpot/
  RevOps/
```

```toml
[knowledge_mapping]
"Salesforce" = "salesforce-knowledge-id"
"HubSpot" = "hubspot-knowledge-id"
"RevOps" = "revops-knowledge-id"
```

mappingはsync rootからの相対POSIXパスに対して、大文字小文字を区別した最長プレフィックス一致です。例えば`Salesforce/Reference/note.md`には`Salesforce/Reference`、次に`Salesforce`の順で最長の設定が使われます。一致しなければ`open_webui.knowledge_id`を使い、どちらもなければ安全な失敗として記録します。1ファイルを複数Knowledgeへ同時登録しません。

設定の優先順位は、既定値、`config.toml`、`.env`、プロセス環境変数の順です。以下を上書きできます。

- `LEONDX_VAULT_PATH`
- `LEONDX_OPEN_WEBUI_BASE_URL`
- `LEONDX_OPEN_WEBUI_HEALTH_PATH`
- `LEONDX_OPEN_WEBUI_API_KEY`
- `LEONDX_OPEN_WEBUI_KNOWLEDGE_ID`
- `LEONDX_SYNC_ROOT`
- `LEONDX_STATE_DB`
- `LEONDX_PROCESSING_TIMEOUT_SECONDS`
- `LEONDX_MAX_RETRIES`

## CLI

```bash
leondx-ai-sync --version
leondx-ai-sync validate-config
leondx-ai-sync scan
leondx-ai-sync check-connection
leondx-ai-sync inspect-open-webui
leondx-ai-sync list-knowledge
leondx-ai-sync upload-one notes/example.md
```

v0.2のコマンドはそのまま利用できます。

### 差分同期

```bash
leondx-ai-sync sync --dry-run
leondx-ai-sync sync
leondx-ai-sync sync --path Salesforce
leondx-ai-sync sync --knowledge-id KNOWLEDGE_ID
leondx-ai-sync sync --retry-failed
leondx-ai-sync sync --full --json
```

`--dry-run`はAPIとSQLiteを書き換えません。`--path`はsync root内だけを許可し、部分同期で無関係なファイルを削除扱いにしません。`--full`は追跡済みremote File IDの存在も確認し、404で存在しないことを確認できた場合に限り新規作成してSQLiteを安全に復旧します。確認できない通信失敗では再作成しないため、重複を避けます。

新規ファイルはupload、処理完了poll、Knowledge登録の順に処理します。変更ファイルはOpen WebUI v0.10.2の`POST /api/v1/files/{file_id}/data/content/update`を使います。このAPIは抽出コンテンツと関連する埋め込みを更新しますが、Open WebUIストレージ上の元ファイルを物理的に置換することは保証しません。

Knowledge変更は同じFile IDを新Knowledgeへ追加してから旧Knowledgeとの関連を解除します。途中失敗は旧Knowledge IDと`pending_knowledge_id`をSQLiteへ残し、`--retry-failed`で再試行できます。

### 監視

```bash
leondx-ai-sync watch
leondx-ai-sync watch --no-initial-sync
```

既定では起動時に通常syncを実行します。`.md`の作成・変更・削除をdebounceし、`.obsidian`、隠しファイル、一時ファイル、symlink、非Markdownを除外します。通信失敗は対象を`failed`にして監視を継続します。Ctrl+Cで安全に終了します。

### 状態表示

```bash
leondx-ai-sync status
leondx-ai-sync status --failed
leondx-ai-sync status --deleted
leondx-ai-sync status --json
```

APIキーは値ではなく設定済みかどうかだけを表示します。失敗一覧には相対パス、安全なエラー分類、最終試行時刻だけを表示します。

## SQLite状態DB

既定ではVault内の`.leondx-ai-sync/state.db`へ、相対パス、SHA-256、サイズ、mtime、Knowledge ID、Open WebUI File ID、状態、日時、エラー分類を保存します。Markdown本文とAPIキーは保存しません。`sync_items.relative_path`が一意で、Knowledge IDはmapping変更時に更新されます。スキーマversionを検証し、書き込みはトランザクションで行います。

## retry/backoff

timeout、接続エラー、HTTP 429、5xxだけを指数バックオフで再試行します。400、401、403、404は再試行しません。404は`--full`や更新時のremote存在確認で安全な復旧判断にだけ使います。

## 削除ポリシー

ローカル削除は既定で`deleted_local`として記録するだけです。remote Knowledgeから削除するには、設定とCLIの両方が必要です。

```toml
[sync]
sync_deletions = true
deletion_max_count = 20
deletion_max_ratio = 0.25
```

```bash
leondx-ai-sync sync --dry-run --confirm-deletions
leondx-ai-sync sync --confirm-deletions
```

対象はSQLiteに保存されたFile IDとKnowledge IDだけです。件数または全追跡件数に対する割合が上限を超えると、削除前に停止します。v0.3はKnowledgeとの関連だけを`delete_file=false`で解除し、グローバルなOpen WebUI Fileオブジェクトを削除しません。そのためFile Managerに孤立ファイルが残る場合があります。

## Open WebUI v0.10.2 API

- upload: `POST /api/v1/files/`
- process poll: `GET /api/v1/files/{file_id}/process/status`
- Knowledge登録: `POST /api/v1/knowledge/{knowledge_id}/file/add`
- 抽出コンテンツ更新: `POST /api/v1/files/{file_id}/data/content/update`
- Knowledge関連解除: `POST /api/v1/knowledge/{knowledge_id}/file/remove?delete_file=false`
- remote存在確認: `GET /api/v1/files/{file_id}`

API差異はinfrastructure層のclientへ集約しています。Knowledge一覧とversion取得はv0.2同様、確認済みの旧レスポンス形式にも対応します。

## セキュリティと公開前確認

- TLS証明書検証を無効化しません。
- APIキー、Authorization、Markdown本文、HTTPレスポンス本文をログや安全な例外へ出しません。
- `.obsidian`とsymlinkを追跡せず、Vault外・sync root外・パストラバーサルを拒否します。
- `config.toml`、`.env`、`state.db`、ログ、実Vaultパスをコミットしないでください。
- 実顧客名、案件名、個人名、売上数字、秘密情報をpublicリポジトリへ入れないでください。

## 制約とトラブルシューティング

- v0.3のupdate、Knowledge移動、削除、長時間watchはOpen WebUI v0.10.2実環境で別途確認が必要です。
- 内容更新APIは物理ファイル置換を保証しません。
- remote削除後もFile Managerに孤立ファイルが残る可能性があります。
- `failed`は`sync --retry-failed`で再試行してください。
- 既存Knowledgeを初めて同期する場合、同一内容がすでに登録されているとOpen WebUIから`Duplicate content`が返ることがあります。この場合は`duplicate_content`として記録され、`status`の`Duplicate`へ集計されます。失敗ではないため`sync --retry-failed`では再試行しません。ローカル内容またはKnowledge割り当てが変われば、通常の同期候補として再評価されます。
- 401/403はAPIキーとKnowledge権限、404復旧失敗はOpen WebUIのversionとFile IDを確認してください。
- Knowledge登録だけがHTTP 400になる場合は、一時的に`[logging] level = "DEBUG"`を設定すると、Knowledge addの400に限ってstatus code、APIキー等をマスクしたレスポンスJSON、送信JSONのキー名を確認できます。通常レベルではレスポンス本文を出力しません。DEBUGログにはサーバーの診断内容が含まれるため、共有前に内容を確認し、調査後はINFOへ戻してください。
- DBスキーマ不一致や破損時は、DBをバックアップしてから原因を確認してください。DB削除はremoteデータを削除しませんが、対応関係を失うため自動再uploadは推奨しません。

GUI、常駐サービス化、複数Vault、逆同期、1ファイルの複数Knowledge登録は未実装です。

## 開発

```bash
ruff check .
ruff format --check .
pytest
python -m build
```

GitHub ActionsはPython 3.12と`contents: read`の最小権限で同じ検証を実行します。

## ライセンス

MIT License
