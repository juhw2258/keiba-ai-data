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

## 2分目標

2分は目標であり、現時点で保証済みの実測値ではない。JRA公式ページの応答、初回キャッシュ、過去対戦対象レース数で変動する。GitHub Actionsの各ステップ時間を実測し、2分以内を確認できるまでは達成扱いにしない。工程や確認対象を削って時間だけを短縮しない。
