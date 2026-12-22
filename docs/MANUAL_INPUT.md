# 貼り付け出馬表・調教入力

## 運用

1. 出馬表と調教情報を貼り付ける。
2. 貼り付け内容を `data/manual_race_input.json` に記録する。
3. GitHub Actions の「Re-score existing JRA collection」を実行する（ファイル更新でも自動起動）。
4. 入力した開催日・競馬場・レース番号を使ってJRA公式から対象レースと全馬の過去4走を新規取得する。
5. 公式取得データの過去走・結果URLは保持し、貼り付けた条件と調教点をランキングに反映する。

出走馬の不一致・重複・対象レース不明はエラーにして、別レースのランキングを誤生成しない。

## 入力ファイル形式

```json
{
  "date": "2026-12-27",
  "venue": "中山",
  "race_number": 11,
  "race_title": "レース名",
  "conditions": {
    "surface": "芝",
    "distance_m": 2500,
    "going": "良",
    "course_variant": "内"
  },
  "runners": [
    {"horse_number": 1, "horse_name": "馬名A"},
    {"horse_number": 2, "horse_name": "馬名B"}
  ],
  "workouts": {
    "1": {
      "score": 88,
      "confidence": 0.9,
      "status": "user_supplied",
      "evidence": ["追走先着", "終い良好", "全体時計"]
    },
    "2": {
      "score": 72,
      "confidence": 0.6,
      "evidence": ["併せ遅れ"]
    }
  }
}
```

- `runners` は全出走馬を記載する。馬番と馬名の組合せでJRA公式データと照合する。
- `workouts` のキーは馬番。score は0〜100、confidence は0〜1。総合scoreだけを渡す場合、confidenceの省略値は0.5。根拠のある項目別採点を優先する。
- 生の調教内容を確認して項目別に採点できる場合は、score の代わりに `component_scores` を使う。項目は `chase`（追走差）、`partner`（併せ相手）、`finish`（終い）、`total_time`（全体時計）、`final_work`（最終追い）、`condition_fit`（条件適応）。重みは順に25%、22%、18%、15%、12%、8%。確認済み項目の重み合計が35%未満なら総合点は出さない。
- 調教点を数値化できない場合は score と component_scores を省略し、短評・観測内容だけを evidence に残す。未確認の点数は作らない。
- 調教の生時計・追走差・併せ相手の実力などは、確認できた項目だけを evidence に記録する。入力した短評を時計計測済みデータと混同しない。

## 重要な制約

この入力アダプターは貼り付けた出馬表をJRA公式から当日取得した出馬表と照合し、調教情報をランキングに渡すもの。手動入力がある場合は古い全レース収集Artifactを流用せず、指定レースを新規収集する。過去走・参考レース・対戦相手の追跡はJRA公式収集データに依存する。公式データ側に対象レースまたは過去走がない場合、勝手に補完せずエラー／証拠不足として扱う。全12工程の実行完了と証拠充足は別判定であり、証拠不足のランキングを完全版とは表示しない。
