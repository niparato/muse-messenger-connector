# 新着の処理

1. 知らせの `new_ids` にある行だけを処理する。行ごとに `python3 ~/workspace/messenger/app/queue_tool.py show <id>` で中身を読む。
2. 行ごとに `~/workspace/messenger/sources/<source>.md` を読み、その決まりに従って返事をする。
3. 決まりのファイルが無い入口は処理せず、持ち主に知らせる。
4. 処理が済んだ行は `python3 ~/workspace/messenger/app/queue_tool.py mark <id>` で記録する。送信に失敗した行は記録しない。
5. `new_ids` に無い未処理の行には返事をしない。別の回がまだ処理している事があり、返すと 2 通になる。`queue_tool.py list` で件数だけを見て、残っていればこのチャットに知らせる。
6. このチャットには短い要約と失敗だけを知らせる。

Worker には触らない。取得と ack は poller が行う。
