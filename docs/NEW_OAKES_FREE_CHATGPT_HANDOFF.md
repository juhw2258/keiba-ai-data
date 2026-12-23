# 新オークスAI：無課金の⑩〜⑫判断フロー

## 無課金の原則

- OpenAI API、その他の有料API・有料データ・有料サービスを使わない。
- GitHub Actionsは無料枠内でのみ使う。無料枠を超える可能性がある場合は実行しない。
- ①の暫定能力ランキングの採点コード・配点・評価工程は変更しない。
- ②〜⑨はGitHub上の無料ローカル処理で分析する。
- ⑩〜⑫は生成AI APIで自動呼び出しせず、ChatGPT画面上で判断する。

## 実行フロー

1. `data/manual_race_input.json` に対象レースの出馬表・調教・分かる範囲の単勝オッズを入力する。
2. GitHub Actions の `Build one pasted JRA provisional ranking` を実行する。
3. 成果物 `new_oakes_ai_assistant_packet.json` を取得する。
4. そのJSONをChatGPTに添付する。ChatGPTは①の点数・順位を変更せず、②〜⑨の分析結果と全馬の根拠を使って⑩〜⑫を判断し、指定JSON形式で返す。
5. 返された判断を `data/chatgpt_decision.json` として保存する。
6. 次のコマンドで全馬・全工程・役割・購入順を検証して最終化する。

```bash
python scripts/new_oakes_ai_apply_decision.py \
  --prediction jra_classic_prediction_final.json \
  --decision data/chatgpt_decision.json \
  --output jra_classic_prediction_finalized.json
```

## 完了判定

- GitHub側の処理結果は⑩〜⑫がChatGPT判断待ちのため、最終予想完成とは表示しない。
- ChatGPTの返却JSONは、全頭の総合順位・役割・購入順・購入境界線・印が揃い、馬番の重複や欠落がない場合のみ適用できる。
- 期待値S・穴S・一変大穴・ピコは既存の数値条件を満たさなければ適用できない。未校正確率で期待値S・穴Sを認定しない。
- ①の能力点と順位は変更しない。欠損データを補完・捏造しない。
- 最終化後もデータ不足工程が残る場合は `PARTIAL_EVIDENCE` のままにする。

## 2分目標・実測

2分は目標であり、実レースで120秒以内の成功を確認するまでは達成扱いにしない。手入力レースを実行すると、GitHub Actionsジョブ開始から①〜⑨とChatGPT引き継ぎパケット生成までを計測し、成果物 `jra_pipeline_timing.json` と Actions の Job Summary に記録する。計測には checkout・Python setup・依存関係インストールも含み、成果物アップロードと校正履歴のGit保存は含まない。

- `within_120_seconds=true` は、引き継ぎパケットが生成され、計測範囲が120秒以内だった場合のみ。
- JRA取得失敗やパケット未生成は、短時間で終了しても達成に数えない。
- 120秒を超えた場合は警告と実測値を残す。工程・全頭・近4走・参考レース・過去対戦レベルを削って短縮しない。
- 実測は対象レース、JRA応答、初回/再利用キャッシュ、出走頭数で変動する。複数の実レースで再現性を確認する。
