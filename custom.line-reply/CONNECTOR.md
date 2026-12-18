# LINE Reply

- `custom.line-reply` は、LINE 公式アカウントに届いたメッセージに返信するだけのコネクター。認証には登録済みの `api_key` 資格情報を使う。これは自分のチャネルのチャネルアクセストークンで、Bearer ヘッダーに載せて送る。

- ヘルパーは `~/workspace/custom-connectors/custom.line-reply/bin/line_reply.py`。できるのは、届いたメッセージの送り主への返信だけ。

- メッセージを受け取る事はできない。受け取りと Webhook の署名の確認は、別の受け口が行う。

## 接続

- 接続は `credentials.request_api_access` で、次の内容で登録した。再接続のときは同じ内容を使うこと:

```json
{
  "provider": "line-reply",
  "auth_scheme": "api_key",
  "placement": "bearer_header",
  "api_hosts": ["api.line.me"]
}
```

- 初めて入れる時は、`/opt/muse/skills/custom-connector-setup/bin/scaffold-connector-docs --provider line-reply` で雛形を作り、このフォルダの `connector.yaml`・`CONNECTOR.md`・`bin/line_reply.py` で置き換える。

- 最初の返信で `status` が 200 なら、つながっている。

## 資格情報の扱い

- 資格情報は登録済みのコネクションが保持する。ヘルパーは `/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py` を読み込み、`hsurr:` で始まる代理値を受け取って、プロバイダが鍵を読む場所に配置する。実物の資格情報への差し替えは、登録済みホストへの承認済みリクエストに対してだけ Muse が行う。

- 鍵、トークン、パスワード、Cookie を、このドキュメント、ヘルパー、コマンド引数、環境変数、ログのいずれにも書かないこと。ユーザーにチャットで貼らせないこと。

- 認証付きリクエストではリダイレクトを無効のままにすること。

- 401 や 403 が返ったら、まずリクエスト側を確認する。ヘルパーが資格情報を付けているか、ホストが登録済みか、配置とスコープが合っているかを見る。

- 資格情報を付けたリクエストがそれでも拒否された場合にだけ、上記の内容に `"reconnect": true` を付けて `credentials.request_api_access` を呼ぶこと。

## 届いたメッセージに返信する

- 届いたメッセージの replyToken を使って返信する。返信は無料で、プッシュの送信枠を使わない。トークンは届いてから約 1 分しか使えず、使えるのは 1 回だけ。これはデータを変更する操作。

```text
python3 ~/workspace/custom-connectors/custom.line-reply/bin/line_reply.py reply <replyToken> <text>
```

- 出力は `status` と `response` を持つ JSON。`status` が 200 なら、LINE がメッセージを受け付けている。

## トークンが切れていた時

- `reply` が `status` 400 と `Invalid reply token` を返した時だけ、そのメッセージの送り主の userId にプッシュで同じ本文を送る。送り主のほかの人には送らない。これはデータを変更する操作で、プッシュの送信枠を 1 通使う。

```text
python3 ~/workspace/custom-connectors/custom.line-reply/bin/line_reply.py push <userId> <text>
```

- 出力の形は `reply` と同じ。

## エラーからの回復

- 時間切れなどで JSON が出ずに失敗した時は、相手に届いている事がある。届いたかが分からない返事は、送り直さず、プッシュにも切り替えない。送り直すと同じ返事が 2 通になる。

- 初回の呼び出しの時間切れは、API の拒否ではなく中継側の詰まりのことがある。資格情報が間違っていると決める前に、上の 401・403 の確認をすること。

## 制限

- このコネクターはメッセージの受信も、Webhook の署名の確認もできない。

- 返信のほかの操作 (送り主でない人へのプッシュ、スタンプ、既読、入力中の表示、画像の取得、bot の情報や送信枠の読み取り) は無い。

- プッシュはチャネルのプランの送信枠を使う。無料プランの枠は小さい。

## 関連スキル

- 他のスキルを探すときは `muse.skill_search`、他のコネクターを探すときは `muse.connector_search` を使うこと。
