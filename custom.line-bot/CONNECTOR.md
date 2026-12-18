# LINE Bot

- `custom.line-bot` は、LINE 公式アカウントをチャットの bot として動かすコネクター。届いたメッセージへの返信、メッセージとスタンプの送信、既読、入力中の表示、相手のプロフィールと送られたファイルの取得ができる。認証には登録済みの `api_key` 資格情報を使う。これは自分のチャネルのチャネルアクセストークンで、Bearer ヘッダーに載せて送る。

- ヘルパーは `~/workspace/custom-connectors/custom.line-bot/bin/line_bot.py`。

- メッセージを受け取る事はできない。受け取りと Webhook の署名の確認は、別の受け口が行う。

- 本物の LINE と Muse では、まだどの操作も試していない。見出しに「未検証」とある操作は、初めて通したらその見出しから「未検証」を消すこと。

## 接続

- 接続は `credentials.request_api_access` で、次の内容で登録した。再接続のときは同じ内容を使うこと:

```json
{
  "provider": "line-bot",
  "auth_scheme": "api_key",
  "placement": "bearer_header",
  "api_hosts": ["api.line.me", "api-data.line.me"]
}
```

- 初めて入れる時は、`/opt/muse/skills/custom-connector-setup/bin/scaffold-connector-docs --provider line-bot` で雛形を作り、このフォルダの `connector.yaml`・`CONNECTOR.md`・`bin/line_bot.py` で置き換える。

- 会話の中で最初の変更を行う前に、無害な読み取りで疎通を確認すること:

```text
python3 ~/workspace/custom-connectors/custom.line-bot/bin/line_bot.py info
```

- 出力は `status` と `response` を持つ JSON。`status` が 200 で `response` に bot の `displayName` があれば、つながっている。

## 資格情報の扱い

- 資格情報は登録済みのコネクションが保持する。ヘルパーは `/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py` を読み込み、`hsurr:` で始まる代理値を受け取って、プロバイダが鍵を読む場所に配置する。実物の資格情報への差し替えは、登録済みホストへの承認済みリクエストに対してだけ Muse が行う。

- 鍵、トークン、パスワード、Cookie を、このドキュメント、ヘルパー、コマンド引数、環境変数、ログのいずれにも書かないこと。ユーザーにチャットで貼らせないこと。

- 認証付きリクエストではリダイレクトを無効のままにすること。

- 401 や 403 が返ったら、まずリクエスト側を確認する。ヘルパーが資格情報を付けているか、ホストが登録済みか、配置とスコープが合っているかを見る。

- 資格情報を付けたリクエストがそれでも拒否された場合にだけ、上記の内容に `"reconnect": true` を付けて `credentials.request_api_access` を呼ぶこと。

## 届いたメッセージ 1 件への返事の流れ

- 受け口から届くメッセージには、送り主の userId、`replyToken`、`markAsReadToken`、メッセージの ID と種類が入っている。

1. 既読を付ける (下の「既読を付ける」)。失敗しても返事は続ける。
2. 返事を考えるのに時間がかかりそうなら、入力中の表示を出す。
3. `reply` で返す。`replyToken` は届いてから 1 分以内に 1 回だけ使える。
4. `reply` が `status` 400 と `Invalid reply token` を返した時だけ、同じメッセージを `push` でその送り主に送る。

## 返信する・送る (未検証)

- `reply` は届いたメッセージの `replyToken` で返す。無料で、プッシュの送信枠を使わない。`push` は userId を指定して送る。チャネルの送信枠を 1 通使う。どちらもデータを変更する操作。

- 送るメッセージは、LINE のメッセージオブジェクトを 1〜5 個並べた JSON の配列にして、標準入力で渡す。1 回の `reply` で 5 個まで送れるので、文とスタンプを一緒に返す時は同じ配列に入れる (`replyToken` は 1 回しか使えない)。

```text
python3 ~/workspace/custom-connectors/custom.line-bot/bin/line_bot.py reply <replyToken> <<'EOF'
[{"type": "text", "text": "了解！"}, {"type": "sticker", "packageId": "446", "stickerId": "1988"}]
EOF
```

```text
python3 ~/workspace/custom-connectors/custom.line-bot/bin/line_bot.py push <userId> <<'EOF'
[{"type": "text", "text": "さっきの続きです"}]
EOF
```

- 文は `{"type": "text", "text": "..."}` (5,000 字まで)。スタンプは `{"type": "sticker", "packageId": "...", "stickerId": "..."}` で、送れるのは LINE が送信用に公開しているスタンプだけ。画像は `{"type": "image", "originalContentUrl": "https://...", "previewImageUrl": "https://..."}` で、HTTPS の URL がある時だけ送れる (VM の中のファイルは送れない)。

- 出力は `status` と `response` を持つ JSON。`status` が 200 なら、LINE がメッセージを受け付けている。400 の時は `response` の `message` と `details` に理由がある。

- `push` を使うのは、届いたメッセージの送り主に `reply` で返せない時。それ以外の人に送る時は、先に持ち主に確かめる。

## 既読を付ける (未検証)

- 届いたメッセージの `markAsReadToken` で、そのメッセージまでを既読にする。トークンに期限は無い。LINE Official Account Manager の応答設定で「チャット」がオンの時だけ効く (オフの時は LINE が自動で既読にする)。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.line-bot/bin/line_bot.py mark-read <markAsReadToken>
```

## 入力中の表示を出す (未検証)

- 1 対 1 のトークに、入力中のアニメーションを出す。秒数は 5・10・15 … 60 のどれか。返事を送るか、秒数が過ぎると消える。相手がトーク画面を開いている時だけ見える。グループには出せない。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.line-bot/bin/line_bot.py loading <userId> <seconds>
```

- 受け付けると `status` は 202。

## 相手のプロフィールを読む (未検証)

- 相手の表示名・アイコンの URL・ステータスメッセージ・言語を読む。読めるのは、友だちに追加した人か、メッセージを送ってきた人 (ブロックした人を除く)。読み取りのみ。

```text
python3 ~/workspace/custom-connectors/custom.line-bot/bin/line_bot.py profile <userId>
```

- `response` から `displayName` などを読む。

## 送られた画像・動画・音声・ファイルを取り出す (未検証)

- メッセージの ID を指定して中身をファイルに保存する。保存した後は、そのファイルを開いて中身を見られる。読み取りのみで、LINE 側は何も変更しない。

```text
python3 ~/workspace/custom-connectors/custom.line-bot/bin/line_bot.py content <messageId> <ファイル名>
```

- 保存できるのは `~/workspace/received/` の中だけ。相対パス (名前だけも) はその中として扱い、無いフォルダは作る。ほかの場所は断る (チャットの相手から来たファイルで、VM のほかのファイルを上書きしないため)。

- `response` から `saved_to`・`bytes`・`content_type` を読む。404 は ID の誤り、410 は相手が送信を取り消した時。

- 202 は、大きい動画や音声を LINE がまだ準備している時。何も保存されないので、少し待ってから同じ命令をやり直す。

- 取り出せるのは、メッセージの `message.contentProvider.type` が `line` の時だけ。`external` の時は、中身の URL が `message.contentProvider.originalContentUrl` にある。

- LINE は送られた中身をしばらくすると消すので、届いたら早めに取り出す。読み取りなので、失敗したら何度やり直してもよい。

## エラーからの回復

- `status` が null の時は、LINE の返事を受け取れていない (理由は `response` の `error`)。

- そのうち `response.not_sent` が true の時は、資格情報の取り出しなどで送る前に止まったので、何も届いていない。原因を直してから送り直してよい。

- `not_sent` が無い時は、時間切れやネットワークの失敗で、相手に届いている事がある。送り直さず、プッシュにも切り替えない。送り直すと同じ返事が 2 通になる。

- 読み取りの操作 (`info`・`profile`・`content`) は、何度やり直してもよい。

- 初回の呼び出しの時間切れは、API の拒否ではなく中継側の詰まりのことがある。資格情報が間違っていると決める前に、無害な `info` の読み取りをもう一度試すこと。

## 制限

- このコネクターはメッセージの受信も、Webhook の署名の確認もできない。

- 友だち全員への一斉送信 (ブロードキャスト) や、複数人への同時送信は無い。

- プッシュはチャネルのプランの送信枠を使う。無料プランの枠は小さい。

## 関連スキル

- 他のスキルを探すときは `muse.skill_search`、他のコネクターを探すときは `muse.connector_search` を使うこと。
