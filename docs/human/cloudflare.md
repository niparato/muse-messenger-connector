# Cloudflare の準備

画面の名前は 2026 年 11 月のものです。変更されることがあります。

1. Cloudflare の画面を開き、アカウントが無ければ作ります。
2. プロフィールの「API Tokens」を開き、「Create Token」を押します。
3. 「Edit Cloudflare Workers」のひな形を選びます。権限に D1 の Edit を足します。対象のアカウントを選んで作成します。
4. トークンをチャットに貼らず、VM ターミナルで次を実行して貼ります。

```bash
python3 ~/workspace/messenger/app/secrets_tool.py read cloudflare-token
```

5. Cloudflare のダッシュボードでアカウントを開き、「Account ID」を写します。

| Muse に渡す物 | 渡し方 |
|---|---|
| Account ID | チャット |
| API トークン | VM ターミナルの入力欄 |
