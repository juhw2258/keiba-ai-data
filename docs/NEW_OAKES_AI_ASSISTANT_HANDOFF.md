# 新オークスAI：ChatGPT判断ハンドオフ

## 無課金での境界

GitHub ActionsからChatGPTの会話モデルを呼び出すには外部API連携が必要になるため、この構成では行わない。OpenAI APIキー・有料API・追加課金は使わない。

その代わり、GitHub Actionsで①〜⑨の確認済みデータと分析結果をJSONにまとめ、⑩〜⑫をChatGPTが判断できるハンドオフ資料として出力する。ChatGPTはその資料を受けて総合判断し、必要な決定結果を返す。ローカルの固定ルールをChatGPTの判断と偽って扱わない。

## 出力

`data/new_oakes_ai_assistant_packet.json`

- ①：完成済みランキングを変更せず保持
- ②〜⑨：工程ごとの分析結果・証拠状況・全馬データを保持
- ⑩：機械側の暫定統合情報を参考資料として保持。最終判断はChatGPTが再評価
- ⑪：既存候補抽出結果と候補監査を参考資料として保持。役割決定はChatGPTが既存基準に沿って行う
- ⑫：全馬を一度ずつ並べる購入順と買い境界線をChatGPTが決定

## GitHubへの受け渡しと最終確定

①〜⑨の処理が成功すると、Actionsは次の2ファイルを対象ブランチへ自動保存する。パケットには工程ごとの証拠状態を保持し、全レースで status=complete が確認できた工程だけを machine_completed_stages に記録する。未取得・部分取得・未実行は完了工程に含めない。

- `jra_classic_prediction_final.json`：①の不変ランキングと②〜⑨の機械分析
- `data/new_oakes_ai_assistant_packet.json`：ChatGPTが⑩〜⑫を判断するための全頭データ・判断テンプレート

ChatGPTはこのパケットを読み、⑩〜⑫の判断を行う。判断JSONを `data/chatgpt_decision.json` に保存すると、最終確定Workflowが自動起動し、既存基準・全頭整合性・購入順・①の不変性を検証して最終JSONとMarkdownを生成する。機械データの保存だけでは最終確定Workflowを起動しない。

## 重要

このハンドオフはAPIを使わずに判断材料を受け渡す仕組みであり、GitHub ActionsだけでChatGPTの会話推論を自動実行するものではない。手動で資料をChatGPTに渡す工程は残る。未検証のデータや判断を完了扱いにしない。
