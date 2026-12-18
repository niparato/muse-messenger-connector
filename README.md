<div align="center">

# muse-messenger-connector

### Muse で LINE・Telegram・Discord の bot を動かすコネクターやつ

[![Python](https://img.shields.io/badge/Python-3-3776AB?style=flat&logo=python&logoColor=white)](#インストール)
[![Meta Muse](https://img.shields.io/badge/Meta-Muse-0467DF?style=flat&logo=meta&logoColor=white)](#概要)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat)](LICENSE)

**届いたメッセージに、Muse が bot として返事をする**

---

</div>

## 概要

Meta の Muse のカスタムコネクター 3 つです。LINE 公式アカウント・Telegram の bot・Discord の bot を、Muse から bot として動かします。

鍵は Muse の保管庫に入れます。台本は鍵を読まず、Muse が渡す代理の値だけを使います。本物の鍵への差し替えは、登録した宛先への通信だけに Muse が行います。

メッセージの受け取りはしません。Webhook を受けて Muse に渡す受け口は、別に用意します。

## 特徴

| | LINE | Telegram | Discord |
|---|---|---|---|
| 返信・送信 | `reply`・`push` | `send` | `reply`・`followup`・`send`・`dm` |
| 写真・ファイルを送る | URL で (メッセージの JSON) | `photo`・`document`・`sticker`・`upload` | `upload` |
| 既読・リアクション | `mark-read` | `react` (既定は 👀) | — |
| 入力中の表示 | `loading` | `typing` | `typing` |
| 相手の情報 | `profile` | `profile` | `profile` |
| 送られたファイル | `content` | `file` | — |
| つながりの確認 | `info` | `info` | `info` |

| 決まり | 中身 |
|---|---|
| 長い文 | 各サービスの上限に収まるように改行か空白で分ける。途中で止まった時は、まだ届いていない残りを返す |
| 送り直し | 送る前に止まった時と、届いたか分からない時を出力で分ける |
| ファイル | 送れるのは `~/workspace/outbox/`、保存できるのは `~/workspace/received/` の中だけ |
| 送りすぎ (429) | 待つ時間が 30 秒以内なら待って送り直す |
| 一斉送信 | 入れていない |

## 処理フロー

```mermaid
flowchart LR
  U[利用者] -->|メッセージ| P[LINE・Telegram・Discord]
  P -->|Webhook| R[受け口]
  R -->|新着| M[Muse]
  M -->|台本と代理の値| S[Muse の鍵の差し替え]
  S -->|本物の鍵| P
  P -->|返事| U
```

## インストール

1. Muse に、使うコネクターのフォルダ (`custom.line-bot` など) を `~/workspace/custom-connectors/` に置いてもらいます。
2. Muse が `credentials.request_api_access` で鍵を登録し、持ち主が安全な入力の画面で鍵を入れます。登録の内容は、各フォルダの `CONNECTOR.md` の「接続」にあります。

| コネクター | 入れる鍵 |
|---|---|
| `custom.line-bot` | LINE のチャネルアクセストークン |
| `custom.telegram-bot` | @BotFather が出したトークン |
| `custom.discord-bot` | 前に `Bot ` を付けた bot のトークン |

3. `info` でつながりを確かめます。

## 使い方

Muse は各フォルダの `CONNECTOR.md` を読んで使います。例えば Telegram で返事をする時は、次のように文を標準入力で渡します。

```bash
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py send <chatId> <replyToMessageId> <<'EOF'
こんにちは
EOF
```

## 試験

```bash
python -m unittest discover -s . -p "test_*.py"
```

## ライセンス

[MIT](LICENSE)
