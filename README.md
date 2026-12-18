<div align="center">

# muse-messenger-connector

### Muse で LINE・Telegram・Discord の bot を動かすコネクターやつ

[![Python](https://img.shields.io/badge/Python-3-3776AB?style=flat&logo=python&logoColor=white)](#インストール)
[![Cloudflare Workers](https://img.shields.io/badge/Cloudflare-Workers%20%2B%20D1-F38020?style=flat&logo=cloudflare&logoColor=white)](worker/)
[![Meta Muse](https://img.shields.io/badge/Meta-Muse-0467DF?style=flat&logo=meta&logoColor=white)](#概要)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat)](LICENSE)

**届いたメッセージで Muse が起きて、bot として返事をする**

---

</div>

## 概要

Meta の Muse を、LINE 公式アカウント・Telegram の bot・Discord の bot として動かすための一式です。

| 部分 | 中身 |
|---|---|
| 受け取り | Cloudflare の Worker が Webhook を受けて D1 にため、Muse の VM の poller が取りに行き、Event Hook が Muse を起こす |
| 返事 | Muse のカスタムコネクター 3 つ (`custom.line-bot`・`custom.telegram-bot`・`custom.discord-bot`) |
| 決まり | 入口ごとの返事の手順 (`sources/`) と、Muse が読む導入手順 (`MUSE.md`) |

コネクターの鍵は Muse の保管庫に入れます。台本は鍵を読まず、Muse が渡す代理の値だけを使います。本物の鍵への差し替えは、登録した宛先への通信だけに Muse が行います。

## 特徴

| | LINE | Telegram | Discord |
|---|---|---|---|
| 受け取り | Webhook | Webhook | `/muse` のスラッシュコマンド |
| 返信・送信 | `reply`・`push` | `send` | `reply`・`followup`・`send`・`dm` |
| 写真・ファイルを送る | URL で (メッセージの JSON) | `photo`・`document`・`sticker`・`upload` | `upload` |
| 既読・リアクション | `mark-read` | `react` (既定は 👀) | — |
| 入力中の表示 | `loading` | `typing` | `typing` |
| 相手の情報 | `profile` | `profile` | `profile` |
| 送られたファイル | `content` | `file` | — |
| つながりの確認 | `info` | `info` | `info` |

| 決まり | 中身 |
|---|---|
| 送れる相手 | 持ち主と許可した人だけ。ほかの人の文は待ちに入り、Muse は起きない |
| 長い文 | 各サービスの上限に収まるように改行か空白で分ける。途中で止まった時は、まだ届いていない残りを返す |
| 送り直し | 送る前に止まった時と、届いたか分からない時を出力で分ける |
| ファイル | 送れるのは `~/workspace/outbox/`、保存できるのは `~/workspace/received/` の中だけ |
| 送りすぎ (429) | 待つ時間が 30 秒以内なら待って送り直す |
| 一斉送信 | 入れていない |

## 処理フロー

```mermaid
flowchart LR
  U[利用者] -->|メッセージ| P[LINE・Telegram・Discord]
  P -->|Webhook| W[Cloudflare Worker と D1]
  Q[VM の poller] -->|30 秒ごとに取得| W
  Q --> K[VM のキュー]
  K --> H[Event Hook]
  H -->|起こす| M[Muse]
  M -->|コネクターと代理の値| S[Muse の鍵の差し替え]
  S -->|本物の鍵| P
  P -->|返事| U
```

## インストール

Muse にこのリポジトリの URL を渡し、「`MUSE.md` の手順で入れて」と頼みます。持ち主がする事は、各サービスの準備 (`docs/human/`) と、鍵を安全な入力の画面か VM ターミナルに入れる事だけです。

| 持ち主の準備 | 手順 |
|---|---|
| Cloudflare | [docs/human/cloudflare.md](docs/human/cloudflare.md) |
| LINE | [docs/human/line.md](docs/human/line.md) |
| Telegram | [docs/human/telegram.md](docs/human/telegram.md) |
| Discord | [docs/human/discord.md](docs/human/discord.md) |

## 使い方

入れた後は、LINE・Telegram・Discord で bot に話しかけるだけです。Muse は 30〜60 秒で起きて返事をします。Discord では `/muse text:話す内容` を使います。

返事の決まり (口調・やってよい事) は、Muse の VM の `~/workspace/messenger/sources/<入口の名前>.md` に書き足せます。

## 試験

```bash
python -m unittest discover -s . -p "test_*.py"
python -m unittest discover -s vm/app -p "test_*.py"
node worker/test_local.mjs
```

## ライセンス

[MIT](LICENSE)
