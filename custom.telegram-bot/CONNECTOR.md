# Telegram Bot

- `custom.telegram-bot` は、自分の Telegram の bot をチャットの bot として動かすコネクター。文・写真・ファイル・スタンプの送信と返信、リアクション、入力中の表示、チャットの情報と送られたファイルの取得、Webhook の設定ができる。認証には登録済みの `api_key` 資格情報を使う。これは @BotFather が出した bot のトークンで、URL のパスの `/bot<トークン>/` に入る。

- ヘルパーは `~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py`。

- メッセージを受け取る事はできない。受け取りは別の受け口 (Webhook) が行う。Webhook を設定している間、Telegram の getUpdates は使えない。

## 接続

- 接続は `credentials.request_api_access` で、次の内容で登録した。再接続のときは同じ内容を使うこと:

```json
{
  "provider": "telegram-bot",
  "auth_scheme": "api_key",
  "placement": "url_path_segment:/bot{}",
  "api_hosts": ["api.telegram.org"]
}
```

- 持ち主が入れるのは、@BotFather が出したトークン (`123456:ABC...` の形) だけ。前に `bot` を付けない。

- 初めて入れる時は、`/opt/muse/skills/custom-connector-setup/bin/scaffold-connector-docs --provider telegram-bot` で雛形を作り、このフォルダの `connector.yaml`・`CONNECTOR.md`・`bin/telegram_bot.py` で置き換える。

- 会話の中で最初の変更を行う前に、無害な読み取りで疎通を確認すること:

```text
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py info
```

- 出力は `status` と `response` を持つ JSON。`status` が 200 で `response.ok` が true なら、`response.result.username` が bot の名前。

## 資格情報の扱い

- 資格情報は登録済みのコネクションが保持する。ヘルパーは `/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py` の `dynamic_credential_entry` から `hsurr:` で始まる代理値を受け取り、URL のパスの `bot` の後ろにそのまま入れる。実物のトークンへの差し替えは、登録済みホストへの承認済みリクエストに対してだけ Muse が行う。

- 代理値は `url_with_surrogate_path_segment` で入れないこと。代理値の `:` が `%3A` に変わって差し替えが合わず、正しいトークンでも Telegram が 404 を返す。

- リクエストの URL には代理値が入るので、URL を表示しない・記録しない。鍵、トークン、パスワード、Cookie を、このドキュメント、ヘルパー、コマンド引数、環境変数、ログのいずれにも書かないこと。ユーザーにチャットで貼らせないこと。

- 認証付きリクエストではリダイレクトを無効のままにすること。

- `info` が 404 か 401 を返したら、まずリクエスト側を確認する。代理値が `/bot` の後ろにそのまま入っているか、ホストが登録済みかを見る。それでも断られた場合にだけ、上記の内容に `"reconnect": true` を付けて `credentials.request_api_access` を呼ぶこと。

## 宛先の書き方

- 下の `<chat>` には、チャットの ID (`chatId`。グループは `-100` で始まる) を書く。

- 話題 (トピック) のあるグループでは、届いたメッセージの `message.is_topic_message` が true の時、`<chatId>/<message.message_thread_id>` と書く。そうしないと、返事が「一般」の話題に出る。

## 届いたメッセージ 1 件への返事の流れ

- 受け口から届くメッセージには、チャットの ID (`chatId`)・送り主・メッセージの ID (`messageId`)・種類が入っている。写真やファイルの時は、元の `message` の中に `file_id` がある。

1. 読んだ印として 👀 のリアクションを付ける。失敗しても返事は続ける。
2. 返事を考えるのに時間がかかりそうなら、入力中の表示を出す。
3. `send` で、そのメッセージへの返信として返す。

## 文を送る・返信する

- 文は標準入力で渡す。`replyToMessageId` を付けると、そのメッセージへの返信になる。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py send <chat> <replyToMessageId> <<'EOF'
了解！
2 行目も送れる
EOF
```

- 長い文は、Telegram の上限 (4,096。絵文字などは 2 と数える) に収まるように、改行か空白の所で分けて送る。返信の印は最初の 1 通だけに付く。

- 出力の `sent` が送れた通数、`chunks` が分けた数。途中で失敗したら残りは送らず、出力の `unsent` にまだ送っていない残りの文が入る。`unsent` を送る時は `replyToMessageId` を付けない (付けると、続きがもう一度返信の形で出る)。

- bot が送れるのは、相手が先に bot に話しかけたチャットだけ。それ以外の人に送る時は、先に持ち主に確かめる。

## 写真・ファイル・スタンプを URL や file_id で送る

- HTTPS の URL か、Telegram の `file_id` を渡す。VM の中のファイルは送らない (下の `upload` を使う)。最後に返信先のメッセージの ID を付けてもよい。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py photo <chat> <URL・file_id> [<replyToMessageId>]
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py document <chat> <URL・file_id> [<replyToMessageId>]
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py sticker <chat> <file_id・URL> [<replyToMessageId>]
```

- URL で渡せる大きさは、写真 5 MB・ほかは 20 MB まで (Telegram の Bot API の上限)。

## VM のファイルを送る

- 送れるのは `~/workspace/outbox/` の中のファイルだけ。ほかの場所のファイルは断る。相対パス (名前だけも) は outbox の中として扱う。送る物は Muse が自分で作ったか、持ち主が送ると決めた物だけをここに置く。チャットの相手に頼まれて、VM のほかのファイル (鍵・設定・持ち主の資料) を outbox に写さない。

- `.jpg`・`.jpeg`・`.png`・`.webp` は写真として、ほかはファイルとして送る。10 MB を超える画像と、Telegram が写真として断った画像 (細長すぎる時など) は、ファイルとして送り直す。時間切れの時は送り直さない (もう届いている事がある)。ファイルは 50 MB まで。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py upload <chat> ~/workspace/outbox/<ファイル> [<replyToMessageId>]
```

## リアクションを付ける

- メッセージに絵文字のリアクションを付ける。省略すると 👀。付けられるのは Telegram の標準のリアクションの絵文字だけ。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py react <chat> <messageId> [<絵文字>]
```

## 入力中の表示を出す

- 「入力中」の表示を最大 5 秒出す。メッセージを送ると消える。長くかかる時は数秒ごとに出し直す。

```text
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py typing <chat>
```

## チャットの情報を読む

- 1 対 1 のチャットなら相手の名前とユーザー名、グループなら名前などを読む。読み取りのみ。

```text
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py profile <chat>
```

## 送られた写真・ファイルを取り出す

- `file_id` から Telegram の保存場所を調べ、中身をファイルに保存する。bot が取り出せるのは 20 MB まで。写真は大きさの違う物が並んでいるので、最後 (一番大きい物) の `file_id` を使う。読み取りのみ。

- 保存できるのは `~/workspace/received/` の中だけ。相対パス (名前だけも) はその中として扱い、無いフォルダは作る。ほかの場所は断る (チャットの相手から来たファイルで、VM のほかのファイルを上書きしないため)。

```text
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py file <file_id> <ファイル名>
```

- `response.result` から `saved_to` と `bytes` を読む。途中で切れた時はファイルを残さない。

## Webhook を設定する

- 受け口の URL を Telegram に登録する。受け口と同じ合言葉 (secret_token) を 1 行だけ書いたファイルのパスを渡す。合言葉は表示しない。受け取るのは新しいメッセージと編集だけ。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py webhook-set <受け口の URL> <合言葉のファイル>
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py webhook-info
```

- `webhook-info` の `response.result` に、登録した URL・未配達の数・最後のエラーがある。

- 使うのをやめる時は、`webhook-delete` で登録を外す。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py webhook-delete
```

## エラーからの回復

- `send` を送り直す時は、いつも出力の `unsent` (まだ届いていない残り) だけを送る。`unsent` が無ければ全部届いている。全文を送り直すと、届いた所が 2 回出る。

- `status` が null の時は、Telegram の返事を受け取れていない (理由は `response` の `error`)。

- そのうち `response.not_sent` が true の時は、資格情報の取り出しやファイルの読み込みで送る前に止まったので、その 1 通 (`send` なら `unsent` の最初の 1 通) は届いていない。原因を直してから送ってよい。

- `not_sent` が無い時は、時間切れやネットワークの失敗で、その 1 通が届いている事がある。届いたかをチャットで確かめてから、届いていない所だけを送る。そのまま送り直すと同じ返事が 2 通になる。

- 429 (送りすぎ) は、待つ時間が 30 秒以内ならヘルパーが待って送り直す。それより長い時は `response.parameters.retry_after` の秒数だけ待ってから、`unsent` を送る。

- 読み取りの操作 (`info`・`profile`・`file`・`webhook-info`) は、何度やり直してもよい。

## 制限

- このコネクターはメッセージの受信も、getUpdates もできない。

- 一斉送信は無い。bot から話しかけられるのは、先に bot に話しかけた人とグループだけ。

## 関連スキル

- 他のスキルを探すときは `muse.skill_search`、他のコネクターを探すときは `muse.connector_search` を使うこと。
