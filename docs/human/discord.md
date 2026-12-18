# Discord の準備

画面の名前は 2026 年 11 月のものです。変更されることがあります。

1. Discord Developer Portal を開き、「New Application」を押します。
2. 「General Information」の「APPLICATION ID」と「PUBLIC KEY」を写します。
3. 「Bot」の「Reset Token」を押して token を作ります。Muse が出すコネクターの入力画面に、前に `Bot ` (B は大文字、後ろに空白 1 つ) を付けた `Bot <token>` の形で貼ります。チャットには貼りません。
4. Muse が Worker を置いたら、「Interactions Endpoint URL」に Muse が示す URL を入れて保存します。Discord がその場で確かめます。
5. 「Installation」でサーバーか自分を選び、アプリを追加します。
6. Muse が `/muse` を登録したら `/muse text:送る文` を使い、Muse が示す送り手の番号が自分のものか確かめます。

| Muse に渡す物 | 渡し方 |
|---|---|
| APPLICATION ID、PUBLIC KEY | チャット |
| bot の token (`Bot ` 付き) | コネクターの入力画面 |
| サーバー 1 つだけで使う時はサーバーの ID | チャット |
| 送り手の番号の確認 | チャット |
