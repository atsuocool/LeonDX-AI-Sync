# LeonDX AI Sync

Obsidian Vault内のMarkdownをOpen WebUIへ連携するための同期ツールです。

v0.2では、設定の読み込み、Markdownファイルの安全な走査、Open WebUIの情報確認、
Knowledge一覧取得、Markdown 1件の手動登録、およびテスト・CI基盤を提供します。
自動監視、差分同期、GUI、SQLite、削除同期はまだ実装していません。

## 必要環境

- Python 3.12

## セットアップ

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
cp config.example.toml config.toml
cp .env.example .env
```

`config.toml`の`vault.path`を、自分のObsidian Vaultのパスへ変更してください。
`config.toml`、`.env`、APIキー、実際のVaultパスはGitへコミットしないでください。

## 設定

設定は次の順で読み込まれ、後にある値が優先されます。

1. アプリケーションの既定値
2. `config.toml`
3. `.env`
4. プロセスの環境変数

利用できる環境変数は次のとおりです。

| 環境変数 | 用途 |
| --- | --- |
| `LEONDX_VAULT_PATH` | Obsidian Vaultのパス |
| `LEONDX_OPEN_WEBUI_BASE_URL` | Open WebUIのベースURL |
| `LEONDX_OPEN_WEBUI_HEALTH_PATH` | 接続確認用パス。既定値は`/health` |
| `LEONDX_OPEN_WEBUI_API_KEY` | Open WebUI APIキー |
| `LEONDX_OPEN_WEBUI_KNOWLEDGE_ID` | 既定の登録先Knowledge ID |

APIキーは`config.toml`からは読み込まず、環境変数
`LEONDX_OPEN_WEBUI_API_KEY`のみから受け取ります。APIキーを設定ファイルへ記載すると、
起動時にエラーになります。

相対Vaultパスを`config.toml`へ記載した場合は、その設定ファイルのあるディレクトリを
基準に解決します。環境変数の相対パスは、実行時のカレントディレクトリを基準にします。

## CLI

設定を検証します。

```bash
leondx-ai-sync validate-config
```

対象Markdownを走査します。同期処理は行わず、件数とVaultからの相対パスだけを表示します。

```bash
leondx-ai-sync scan
```

Open WebUIのヘルスチェックを実行します。タイムアウトは10秒で、TLS証明書検証は有効です。
公開の`/health`にはAPIキーを送信しません。

```bash
leondx-ai-sync check-connection
```

Open WebUIのhealthとversionをまとめて確認します。

```bash
leondx-ai-sync inspect-open-webui
```

APIキーで参照できるKnowledgeのID、名前、アクセス種別を表示します。

```bash
leondx-ai-sync list-knowledge
```

Vault内のMarkdown 1件を手動登録します。登録先は`config.toml`の
`open_webui.knowledge_id`、環境変数、または`--knowledge-id`で指定できます。

```bash
leondx-ai-sync upload-one notes/example.md
leondx-ai-sync upload-one notes/example.md --knowledge-id KNOWLEDGE_ID
```

手動登録では次の処理を順番に行います。

1. 対象Knowledgeと書き込み権限を確認
2. Markdownを`/api/v1/files/`へアップロード
3. Open WebUI側のファイル処理完了を待機
4. `/api/v1/knowledge/{id}/file/add`でKnowledgeへ登録

各HTTPリクエストのタイムアウトは10秒、非同期ファイル処理の待機上限は60秒です。
認証が必要なAPIにはBearerトークンを送り、公開のhealthとversion APIには送りません。
TLS証明書検証を無効化する設定はありません。

別の設定ファイルを使う場合は各コマンドへ`--config`を指定します。

```bash
leondx-ai-sync scan --config /path/to/config.toml
```

## Markdown走査の安全方針

- 対象は拡張子が`.md`のファイルのみです。
- `.obsidian`ディレクトリは走査しません。
- symlinkのファイルとディレクトリは追跡しません。
- Vaultが存在しない、ディレクトリではない、またはsymlinkの場合は明示的なエラーにします。
- `upload-one`はVault外、`.obsidian`内、symlink経由のファイルを拒否します。

## v0.2の制限

- 自動監視、差分同期、SQLite、GUI、削除同期はありません。
- ファイルupload成功後に処理またはKnowledge登録が失敗した場合、Open WebUI側に未登録ファイルが残る可能性があります。v0.2では自動削除しません。
- Open WebUIのAPI仕様差異はクライアントのendpoint定義とレスポンス互換処理へ集約していますが、実環境での確認が必要です。

## 開発

```bash
ruff check .
ruff format --check .
pytest
```

GitHub ActionsでもPython 3.12を使用し、同じruffとpytestを実行します。

## ライセンス

MIT License
