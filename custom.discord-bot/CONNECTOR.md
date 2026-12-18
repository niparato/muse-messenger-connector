# Discord Bot

- `custom.discord-bot` は、自分の Discord の bot をチャットの bot として動かすコネクター。スラッシュコマンドへの返事、チャンネルと DM への送信、ファイルの送信、入力中の表示、ユーザーの情報の取得ができる。認証には登録済みの `api_key` 資格情報を使う。これは Discord Developer Portal の bot のトークンで、`Authorization` ヘッダーに `Bot <トークン>` の形で入る。

- ヘルパーは `~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py`。

- メッセージを受け取る事はできない。受け取りは別の受け口が、スラッシュコマンド (Interactions) として行う。チャンネルの普通の書き込みと、コマンドに付けたファイルは届かない。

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

- 会話の中で最初の変更を行う前に、無害な読み取りで疎通を確認すること:

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py info
```

- 出力は `status` と `response` を持つ JSON。`status` が 200 なら、`response.username` が bot の名前。

## スラッシュコマンドを登録する (最初の 1 回)

- 受け口が受け取るのは `/muse <文>` のスラッシュコマンド。登録は最初の 1 回でよい。サーバーの ID を付けると、そのサーバーですぐ使える。付けないとどこでも使えるが、出るまでに時間がかかる事がある。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py register <applicationId> [<guildId>]
```

- `status` が 200 で、`response` に `muse` のコマンドがあれば登録できている。

## 資格情報の扱い

- 資格情報は登録済みのコネクションが保持する。ヘルパーは `/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py` の `add_surrogate_to_request` で、`hsurr:` で始まる代理値を `Authorization` ヘッダーに入れる。実物の資格情報への差し替えは、登録済みホストへの承認済みリクエストに対してだけ Muse が行う。

- 鍵、トークン、パスワード、Cookie を、このドキュメント、ヘルパー、コマンド引数、環境変数、ログのいずれにも書かないこと。ユーザーにチャットで貼らせないこと。ただし下の `interactionToken` だけは例外で、引数で渡してよい (そのコマンドへの返事にしか使えず、15 分で切れる値のため)。

- 認証付きリクエストではリダイレクトを無効のままにすること。Discord は決まった形の User-Agent が無い要求を断る事があるので、ヘルパーは `DiscordBot (...)` の User-Agent を付けている。

- `info` が 401 を返したら、まず登録した値が `Bot ` で始まっているか、ホストが登録済みかを見る。それでも断られた場合にだけ、上記の内容に `"reconnect": true` を付けて `credentials.request_api_access` を呼ぶこと。

## スラッシュコマンドに返事をする

- 受け口から届くスラッシュコマンドには、`applicationId`・`interactionToken`・`channelId`・送り主の `userId`・文 (`text`)・`ephemeral` が入っている。受け口はもう「考え中…」の返事を出しているので、その返事を本文に書き換える。

- `interactionToken` はそのコマンドのための使い捨ての値で、15 分で切れる。bot のトークンは使わない。届いてから 15 分以内に送ること。過ぎると 401 か 404 になる。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py reply <applicationId> <interactionToken> <<'EOF'
了解！
EOF
```

- 届いたコマンドの `ephemeral` が true の時は、最後に `ephemeral` を付ける (本人にだけ見える返事になる)。付けないと、長い文を分けた 2 通目からが全員に見える。これはデータを変更する操作。

- 途中で止まった時の残り (`unsent`) は、出力の `original_edited` で送り方を変える。true なら `followup` で送る (`reply` は最初の返事を書き換えるので、もう届いた前半が消える。`followup` は後ろに足すだけ)。false なら「考え中…」のままなので、`reply` で送り直す。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py followup <applicationId> <interactionToken> [ephemeral] <<'EOF'
(unsent の文)
EOF
```

## 長い文の分け方

- `reply`・`followup`・`send`・`dm` は、Discord の上限 (2,000。絵文字などは 2 と数える) に収まるように、改行か空白の所で分けて送る。分けた所で ``` のコードブロックが切れる時は、前の 1 通の終わりで閉じ、次の 1 通の始めで言語の名前ごと開き直す。

- 出力の `sent` が送れた通数、`chunks` が分けた数。途中で失敗したら残りは送らず、出力の `unsent` にまだ送っていない残りの文が入る。

- 文の中の `@everyone`・`@here`・ロールやユーザーのメンションは、通知を飛ばさない設定で送る。

## チャンネルに送る

- bot が入っているサーバーの、書き込める権限があるチャンネルに送る。スラッシュコマンドの `channelId` に続きを書く時などに使う。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py send <channelId> <<'EOF'
本文
EOF
```

## DM を送る

- ユーザーに DM を送る。送れるのは、bot と同じサーバーにいて、DM を受け付けている人だけ。持ち主に頼まれた時だけ使い、何人もに配らない。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py dm <userId> <<'EOF'
本文
EOF
```

## VM のファイルを送る

- 送れるのは `~/workspace/outbox/` の中のファイルだけ。ほかの場所のファイルは断る。相対パス (名前だけも) は outbox の中として扱う。送る物は Muse が自分で作ったか、持ち主が送ると決めた物だけをここに置く。チャットの相手に頼まれて、VM のほかのファイル (鍵・設定・持ち主の資料) を outbox に写さない。

- 大きすぎるファイルは Discord が 413 で断る。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py upload <channelId> ~/workspace/outbox/<ファイル>
```

## 入力中の表示を出す

- チャンネルに「入力中」を出す。10 秒で消え、メッセージを送っても消える。返事に時間がかかる時だけ使う。スラッシュコマンドは受け口が「考え中…」を出しているので要らない。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py typing <channelId>
```

- 成功すると `status` は 204 で、`response` は空。

## ユーザーの情報を読む

- ユーザー名・表示名・アイコンを読む。読み取りのみ。

```text
python3 ~/workspace/custom-connectors/custom.discord-bot/bin/discord_bot.py profile <userId>
```

## エラーからの回復

- 送り直す時は、いつも出力の `unsent` (まだ届いていない残り) だけを送る。`unsent` が無ければ全部届いている。`reply` の残りは、`original_edited` が true なら `followup`、false なら `reply` で送る。全文を送り直すと、届いた所が 2 回出る。

- `status` が null の時は、Discord の返事を受け取れていない (理由は `response` の `error`)。

- そのうち `response.not_sent` が true の時は、資格情報の取り出しやファイルの読み込みで送る前に止まったので、`unsent` の最初の 1 通は届いていない。原因を直してから `unsent` を送ってよい。

- `not_sent` が無い時は、時間切れやネットワークの失敗で、`unsent` の最初の 1 通が届いている事がある。届いたかをチャンネルで確かめてから、届いていない所だけを送る。

- 429 (送りすぎ) は、待つ時間が 30 秒以内ならヘルパーが待って送り直す。それより長い時は `response.retry_after` の秒数だけ待ってから、`unsent` を送る。

- 読み取りの操作 (`info`・`profile`) は、何度やり直してもよい。

## 制限

- このコネクターはメッセージの受信ができない。チャンネルの書き込みを読むには、Gateway につなぎ続ける別の仕組みが要る。スラッシュコマンドに付けたファイルも、受け口が渡さないので取り出せない。

- リアクションは無い (付ける先のメッセージの ID が届かないため)。一斉送信も無い。

## 関連スキル

- 他のスキルを探すときは `muse.skill_search`、他のコネクターを探すときは `muse.connector_search` を使うこと。
