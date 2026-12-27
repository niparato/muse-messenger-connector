# VM の受信アプリ

VM の `~/workspace/messenger/app/` に置くファイルの説明です。置き方の手順は、リポジトリの根の `MUSE.md` にあります。

## ファイルと命令

| ファイル | 使い方 |
|---|---|
| `poller.py` | `python3 poller.py` で取得、保存、ack |
| `store.py` | ローカル SQLite の保存処理 |
| `queue_tool.py` | `list`、`pending-json`、`show <id>`、`history <source> <sender> [--like <id>]`、`mark <id>`、`waiting`、`stats`、`allow`・`deny`・`owner <source> <sender>` |
| `hook_check.py` | Hook 用に新着を調べる。`--commit` で起動済みを記録 |
| `secrets_tool.py` | `new <name> [--force]`、`read <name>`、`path <name>`、`exists <name>` |

`history` は新しい順に選んだ最大 `--limit` 件を古い順に出します。`--like <id>` を付けると、その行と同じ会話に絞り、会話が分からない古い行の数を最後に出します。

返事は、リポジトリの `custom.line-bot`・`custom.telegram-bot`・`custom.discord-bot` のコネクターで送ります。

鍵をチャットやログに出さないでください。`read` は VM ターミナルで入力します。

## config.json

`config.example.json` を写し、権限を 600 にします。

| キー | 内容 |
|---|---|
| `worker_url` | Worker の URL |
| `fetch_token_file` | FETCH_TOKEN のファイル。`~` を展開。`fetch_token` より優先 |
| `fetch_token` | 旧形式の FETCH_TOKEN |
| `sources` | 入口名と設定の対応。作った入口だけ書く |
| `type` | `line`、`telegram`、`discord` |
| `owner_id` | 持ち主の送り手 ID |
| `allowed_ids` | ほかに許可する送り手 ID の配列 |
| `deny_text` | Discord の未許可相手への文 |

## 環境変数

| 名前 | 内容 |
|---|---|
| `MESSENGER_CONFIG` | config.json のパス |
| `MESSENGER_DATA_DIR` | キューと状態のフォルダ |
| `MESSENGER_SECRETS_DIR` | 鍵のフォルダ。既定は `~/.config/muse-messenger/` |
| `MESSENGER_DISCORD_API_BASE` | 試験の時だけ変える Discord API のベース URL (未許可の相手への断りの返事) |

試験は次を実行します。

```bash
python3 -m unittest discover -p "test_*.py"
```
