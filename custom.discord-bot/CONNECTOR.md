# Discord Bot

- `custom.discord-bot` は、自分の Discord の bot をチャットの bot として動かすコネクター。スラッシュコマンドへの返事、チャンネルと DM への送信と返信、ファイルの送信、リアクション、入力中の表示、ユーザーの情報と送られたファイルの取得ができる。認証には登録済みの `api_key` 資格情報を使う。これは Discord Developer Portal の bot のトークンで、`Authorization` ヘッダーに `Bot <トークン>` の形で入る。

- ヘルパーは `~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py`。

- メッセージを受け取る事はできない。受け取りは別の受け口が、スラッシュコマンド (Interactions) として行う。チャンネルの普通の書き込みは受け取らない。

- 本物の Discord と Muse では、まだどの操作も試していない。見出しに「未検証」とある操作は、初めて通したらその見出しから「未検証」を消すこと。

## 接続

- 接続は `credentials.request_api_access` で、次の内容で登録した。再接続のときは同じ内容を使うこと:

```json
{
  "provider": "discord-bot",
  "auth_scheme": "api_key",
  "placement": "custom_header:Authorization",
  "api_hosts": ["discord.com"]
}
```

- **持ち主には、トークンの前に `Bot ` (B は大文字、後ろに空白 1 つ) を付けた `Bot <トークン>` を丸ごと入れてもらう。** Muse の差し替えは、代理値がヘッダーの値の全部の時だけ効く。ヘルパーの側で `Bot ` を足すと差し替えが合わず、Discord が 401 を返す。

- 初めて入れる時は、`/opt/muse/skills/custom-connector-setup/bin/scaffold-connector-docs --provider discord-bot` で雛形を作り、このフォルダの `connector.yaml`・`CONNECTOR.md`・`bin/discord_bot.py` で置き換える。

- 会話の中で最初の変更を行う前に、無害な読み取りで疎通を確認すること (未検証):

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py info
```

- 出力は `status` と `response` を持つ JSON。`status` が 200 なら、`response.username` が bot の名前。

## 資格情報の扱い

- 資格情報は登録済みのコネクションが保持する。ヘルパーは `/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py` の `add_surrogate_to_request` で、`hsurr:` で始まる代理値を `Authorization` ヘッダーに入れる。実物の資格情報への差し替えは、登録済みホストへの承認済みリクエストに対してだけ Muse が行う。

- 鍵、トークン、パスワード、Cookie を、このドキュメント、ヘルパー、コマンド引数、環境変数、ログのいずれにも書かないこと。ユーザーにチャットで貼らせないこと。

- 認証付きリクエストではリダイレクトを無効のままにすること。Discord は決まった形の User-Agent が無い要求を断る事があるので、ヘルパーは `DiscordBot (...)` の User-Agent を付けている。

- `info` が 401 を返したら、まず登録した値が `Bot ` で始まっているか、ホストが登録済みかを見る。それでも断られた場合にだけ、上記の内容に `"reconnect": true` を付けて `credentials.request_api_access` を呼ぶこと。

## スラッシュコマンドに返事をする (未検証)

- 受け口から届くスラッシュコマンドには、`applicationId`・`interactionToken`・`channelId`・送り主の `userId`・文 (`text`)・`ephemeral` が入っている。受け口はもう「考え中…」の返事を出しているので、その返事を本文に書き換える。

- `interactionToken` はそのコマンドのための使い捨ての合言葉で、15 分で切れる。bot のトークンは使わない。届いてから 15 分以内に送ること。過ぎると 401 か 404 になる。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py reply <applicationId> <interactionToken> <<'EOF'
了解！
EOF
```

- 届いたコマンドの `ephemeral` が true の時は、最後に `ephemeral` を付ける (本人にだけ見える返事になる)。付けないと、2,000 字を超えて分けた 2 通目からが全員に見える。

- 文は 2,000 字ごとに分けて送る。出力の `sent` が送れた通数、`chunks` が分けた数。途中で失敗したら残りは送らない。これはデータを変更する操作。

## チャンネルに送る・返信する (未検証)

- bot が入っているサーバーの、書き込める権限があるチャンネルに送る。`replyToMessageId` を付けると、そのメッセージへの返信になる。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py send <channelId> [<replyToMessageId>] <<'EOF'
本文
EOF
```

- 文の中の `@everyone`・`@here`・ロールやユーザーのメンションは、通知を飛ばさない設定で送る。

## DM を送る (未検証)

- ユーザーに DM を送る。送れるのは、bot と同じサーバーにいて、DM を受け付けている人だけ。持ち主に頼まれた時だけ使い、何人もに配らない。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py dm <userId> <<'EOF'
本文
EOF
```

## ファイルを送る (未検証)

- VM の中のファイルをチャンネルに送る。大きすぎるファイルは Discord が 413 で断る。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py upload <channelId> <path>
```

## リアクションを付ける (未検証)

- メッセージに絵文字を付ける。サーバーの独自の絵文字は `名前:ID` で渡す。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py react <channelId> <messageId> <絵文字>
```

- 成功すると `status` は 204 で、`response` は空。

## 入力中の表示を出す (未検証)

- チャンネルに「入力中」を出す。10 秒で消え、メッセージを送っても消える。返事に時間がかかる時だけ使う。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py typing <channelId>
```

## ユーザーの情報を読む (未検証)

- ユーザー名・表示名・アイコンを読む。読み取りのみ。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py profile <userId>
```

## 送られたファイルを取り出す (未検証)

- 添付ファイルの URL (`cdn.discordapp.com` か `media.discordapp.net`) から中身を保存する。この URL には期限があるので、届いたら早めに取り出す。bot のトークンは使わない。読み取りのみ。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py file <attachmentUrl> <outputPath>
```

- `response` から `saved_to` と `bytes` を読む。

## エラーからの回復

- `status` が null の時は、時間切れやネットワークの失敗で Discord の返事を受け取れていない (理由は `response` の `error`)。相手に届いている事があるので、送り直さない。送り直すと同じ返事が 2 通になる。

- 429 の時は `response.retry_after` の秒数だけ待ってから送る。

## 制限

- このコネクターはメッセージの受信ができない。チャンネルの書き込みを読むには、Gateway につなぎ続ける別の仕組みが要る。

- 一斉送信は無い。

## 関連スキル

- 他のスキルを探すときは `muse.skill_search`、他のコネクターを探すときは `muse.connector_search` を使うこと。
