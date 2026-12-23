# 貼り付け出馬表・調教入力

## 運用

1. 出馬表と調教情報を貼り付ける。
2. 貼り付け内容を `data/manual_race_input.json` に記録する。
3. `data/manual_race_input.json` の更新で「Build one pasted JRA provisional ranking」が自動起動する。全レース再計算ワークフローとは分離している。
4. 入力した開催日・競馬場・レース番号を使ってJRA公式から対象レースと全馬の過去4走を新規取得する。
5. 公式取得データの過去走・結果URLは保持し、貼り付けた条件と調教点をランキングに反映する。
6. 過去走が4走未満の馬は、JRA公式馬プロフィールで出走歴を照合する。除外・取消は実際の出走に数えず、その分だけ過去へさかのぼる。プロフィール確認に失敗した場合や、過去走結果URLが欠ける場合は取得完了にしない。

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
    {"horse_number": 1, "horse_name": "馬名A", "gate_number": 1},
    {"horse_number": 2, "horse_name": "馬名B", "gate_number": 1}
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

- `runners` は全出走馬を記載する。馬番と馬名の組合せでJRA公式データと照合する。開催日・競馬場・R番号・芝/ダート・距離は必須。
- 枠番が出馬表にある場合は `gate_number`（または `frame_number`）を1〜8で入力する。JRA公式取得で枠番が欠けている場合に限り貼付値を補い、公式値と不一致なら処理を停止する。枠番が不明なら省略し、推測しない。馬場状態はJRA公式で未発表なら未入力のまま扱い、推定で埋めない。公式発表後に取得できれば条件補正へ反映する。欠落や重複がある必須項目は資料確定を未完了にする。
- `workouts` のキーは馬番。score は0〜100、confidence は0〜1。総合scoreだけを渡す場合、confidenceの省略値は0.5。根拠のある項目別採点を優先する。
- 単勝オッズが分かる場合は `market` に `{"source":"user_pasted_odds","horses":{"1":{"win_odds":3.2}}}` の形式で馬番ごとに入力する。単純な数値（例：`"1": 3.2`）も受け付ける。未発表・不明のオッズは省略し、期待値・単勝判定を推測で作らない。
- 生の調教内容を確認して項目別に採点できる場合は、score の代わりに `component_scores` を使う。項目は `chase`（追走差）、`partner`（併せ相手）、`finish`（終い）、`total_time`（全体時計）、`final_work`（最終追い）、`condition_fit`（条件適応）。重みは順に25%、22%、18%、15%、12%、8%。確認済み項目の重み合計が35%未満なら総合点は出さない。
- 調教点を数値化できない場合は score と component_scores を省略し、短評・観測内容だけを evidence に残す。未確認の点数は作らない。
- 調教の生時計・追走差・併せ相手の実力などは、確認できた項目だけを evidence に記録する。入力した短評を時計計測済みデータと混同しない。

### 生の調教時計を渡す場合

総合調教点を手入力する代わりに、確認できた生時計を `workout_observations` で渡せます。時計の比較は同じ日・調教センター・コース・方向・馬場・距離の組だけで行い、比較対象が5頭未満なら時計順位を採点しません。

```json
{
  "workout_observations": {
    "format": "jvlink_raw",
    "source": "JV-Link出力",
    "horses": {
      "1": {
        "workouts": [{
          "date": "2026-12-24",
          "training_type": "wood",
          "center": "美浦",
          "course": "W",
          "direction": "右",
          "going": "良",
          "total_distance_f": 6,
          "total_4f_seconds": 51.2,
          "total_2f_seconds": 24.3,
          "last_1f_seconds": 12.1,
          "partner_names": ["併せ相手名"],
          "partner_result": "先着"
        }]
      },
      "2": {"workouts": [{"date": "2026-12-24", "training_type": "wood", "center": "美浦", "course": "W", "direction": "右", "going": "良", "total_distance_f": 6, "total_4f_seconds": 51.5, "total_2f_seconds": 24.5, "last_1f_seconds": 12.2}]},
      "3": {"workouts": [{"date": "2026-12-24", "training_type": "wood", "center": "美浦", "course": "W", "direction": "右", "going": "良", "total_distance_f": 6, "total_4f_seconds": 51.7, "total_2f_seconds": 24.6, "last_1f_seconds": 12.3}]},
      "4": {"workouts": [{"date": "2026-12-24", "training_type": "wood", "center": "美浦", "course": "W", "direction": "右", "going": "良", "total_distance_f": 6, "total_4f_seconds": 51.9, "total_2f_seconds": 24.8, "last_1f_seconds": 12.4}]},
      "5": {"workouts": [{"date": "2026-12-24", "training_type": "wood", "center": "美浦", "course": "W", "direction": "右", "going": "良", "total_distance_f": 6, "total_4f_seconds": 52.1, "total_2f_seconds": 25.0, "last_1f_seconds": 12.5}]}
    }
  }
}
```

- `format` は `jvlink_raw` / `netkeiba_public` / `jra_paste`。`jra_paste` はユーザーが貼り付けたJRA調教表を同じ生時計スキーマへ変換した場合に使う。
- `horses` のキーは出走馬番。対象レースにいない馬番は受け付けません。
- `jvlink_raw` と `jra_paste` は `total_4f_seconds` / `total_3f_seconds` / `total_2f_seconds`、`netkeiba_public` は `total_time_seconds` / `last_2f_seconds` を使います。JRA調教表の表示列を秒へ変換するときは、資料に明記された区間だけを入力し、表示されていない区間を推測で作らないでください。
- 時計がない項目、併せ相手が照合できない項目は欠損のままです。時計順位だけで追走差や併せ相手の強さを推定しません。

## 重要な制約

この入力アダプターは貼り付けた出馬表をJRA公式から当日取得した出馬表と照合し、調教情報をランキングに渡すもの。手動入力がある場合は古い全レース収集Artifactを流用せず、指定レースを新規収集する。手入力1レース専用ワークフローは、貼り付けた出馬表をJRA公式データに照合した後、netkeibaの公開調教ページ（最終追切時計 type=2、公開A〜D評価 type=3）も取得を試みる。ログイン・有料会員制限の回避は行わず、公開ページに実際に表示された行だけを採用する。利用者が `workout_observations` を明示入力した場合はその生観測値を優先し、ない場合は公開取得値を使う。どちらも利用できない馬は手入力の根拠付き調教点だけを補助として使い、点数がない場合は未評価のままにする。時計は同日・同センター・同コース・同馬場・同距離など比較条件が一致し、5頭以上の集団がある場合だけ順位化する。併せ相手の能力は今回出走馬の調教を除いた基礎能力点で照合する。過去走・参考レース・対戦相手の追跡はJRA公式収集データに依存する。公式データ側に対象レースまたは過去走がない場合、勝手に補完せずエラー／証拠不足として扱う。全13工程の実行完了と証拠充足は別判定であり、証拠不足のランキングを完全版とは表示しない。


## ChatGPTへ貼り付けて実行する標準フロー（確認待ちなし）

ユーザーは出馬表・調教をこの会話へ貼るだけ。JSON作成、GitHub画面操作、追加確認は要求しない。貼付を受け取ったChatGPTが直ちに以下を実行する。

1. 出馬表から開催日・競馬場・R・条件・全頭の馬番と馬名を抽出する。
2. 調教欄があれば、時計・追走差・併せ相手・終い・日付・コースを馬番に紐付ける。未記載情報は作らない。調教が後続投稿で届いた場合は同一レースの入力を更新し、最新データで再実行する。
3. 入力検証後、`data/manual_race_input.json` をGitHubの対象ブランチ `systemize/new-oakes-12-stage-output` へコミットする。
4. 同ファイルへのpushをトリガーとして `Build one pasted JRA provisional ranking` が自動起動する。Actions画面での手動起動は不要。
5. 実行中はGitHub Actionsのrun/jobを追跡し、成功後にArtifactの `jra_provisional_ranking.json` と `new_oakes_ai_assistant_packet.json` を取得する。失敗時はログから原因を特定し、既存基準を変えずに修正可能なものだけ修正して再実行する。
6. ①は `jra_provisional_ranking.json` に記録されたシステム生成の全馬順位・点数をそのまま表示する。ChatGPTが①を作成・再採点・並べ替え・推測補完することは禁止。システム出力がない場合は①を出さず停止する。
7. 取得した機械パケットに基づき、①を固定したまま⑩〜⑫を判断する。機械処理の成功と証拠充足は分けて報告し、不足根拠は明記する。

出馬表だけが先に届いた場合も、受信時点で直ちに登録・実行する。調教が後から届いた場合は同じレース入力へ追記して再実行し、調教込みの最新版を返す。調教点がない馬に点数を作らない。

GitHub Actionsは入力ファイルへのpushを検知して自動実行する。ChatGPTへの貼付をGitHubが直接監視するのではなく、ChatGPTが貼付を受け取った直後にGitHubへ入力を反映する運用とする。
