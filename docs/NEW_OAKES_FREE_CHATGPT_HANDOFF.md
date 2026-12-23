# 新オークスAI：無課金の⑩〜⑫判断フロー

## 無課金の原則

- OpenAI API、その他の有料API・有料データ・有料サービスを使わない。
- GitHub Actionsは無料枠内でのみ使う。無料枠を超える可能性がある場合は実行しない。
- ①の暫定能力ランキングの採点コード・配点・評価工程は変更しない。
- ②〜⑨はGitHub上の無料ローカル処理で分析する。
- ⑩〜⑫はChatGPT画面上で判断し、生成AI APIから自動呼び出ししない。

## 実行フロー

1. `data/manual_race_input.json` に対象レースの出馬表・調教・分かる範囲の単勝オッズを入力する。
2. GitHub Actions の `Build one pasted JRA provisional ranking` を実行する。
3. 成果物 `new_oakes_ai_assistant_packet.json` を取得する。
4. JSONをChatGPTに添付し、「添付パケットの全頭・全根拠を確認し、①は変更せず⑩〜⑫を判断。各レースの `decision_template` を埋めた完成JSONだけを返す」と依頼する。
5. ChatGPTはテンプレートの `race_key` と2つの開始・引継ぎ時刻を保持し、全馬の総合順位・理由・役割・購入順・印を判断して埋める。空欄や仮順位を残さず、判断完了直前の実時刻を `assistant_judgment_completed_at_utc` に記録する。複数レースの場合は各レースの判断オブジェクトを1つのJSON配列にまとめて返す。
6. 返されたJSONを `data/chatgpt_decision.json` として保存する。
7. `jra_classic_prediction_final.json` と `data/chatgpt_decision.json` を対象ブランチに配置してコミットする。
8. 2つのJSONを同じコミットで対象ブランチにpushすると、**Finalize ChatGPT 新オークスAI decision** が自動起動する。開発ブランチ上でも動くpushトリガーを設定済み。デフォルトブランチにワークフローがない状態ではworkflow_dispatchに依存しない。
9. 完了後、Actions Artifactの `new-oakes-finalized-*` から最終JSONと完成版Markdownを取得する。全馬・全工程・役割・購入順・購入境界線を検証し、不整合があれば処理を失敗させる。

### decision_template の使い方

パケット内の各レースに、馬番を全頭分並べた `decision_template` を同梱する。これは記入用の空欄テンプレートであり、未記入のまま最終化してはいけない。

- `stage10.integrated_ranking`：全馬の順位を1位から重複なく付け、0〜100点と個別理由を入力する。
- `stage11`：全頭比較の結論、レース自信度、ペース、役割、役割ごとの選定理由を入力する。該当なしはnull/空配列のままでよいが、その理由は必ず書く。
- `stage12`：全馬を購入優先順に一度ずつ並べ、購入境界線（最大6頭）、全馬の印、結論を入力する。
- テンプレートの馬番一覧は全頭漏れ防止用。購入順・総合順位・役割を機械の仮案どおりにする必要はない。必ず全頭を独立して再評価する。

## 役割選定・購入頭数の固定ゲート

- 軸2〜4頭、期待値S最大1頭、穴S最大1頭、一変大穴最大1頭、ピコ最大5頭、紐最大6頭。役割の重複は可。条件未達は該当なし。
- 期待値S：校正済み確率、期待値1.05以上、勝率が単勝オッズ由来の市場想定勝率を上回ること。
- 単勝可能：校正済み確率、勝率8%以上、期待値1.0以上。
- 穴S：校正済み確率、単勝オッズ8倍以上、3着以内率18%以上、過去対戦レベル平均70以上。
- 一変大穴：上昇トレンド8以上、調教点90以上、調教根拠信頼度0.7以上、単勝オッズ10倍以上。
- ピコ：総合順位が下位半分、過去走最高点が全頭平均より4点以上高く、過去対戦レベル最高点65以上。
- 紐：過去走最高点・平均点・対戦レベル・3着以内率・今回条件適性・展開適性の6項目中2項目以上を満たす。能力順位だけで選ばない。
- 購入順は全馬を重複なく並べ、購入境界線は最大6頭。紐を含む役割候補の漏れを全頭点検する。

同じ処理はローカル実行も可能：

```bash
python scripts/new_oakes_ai_apply_decision.py \
  --prediction jra_classic_prediction_final.json \
  --decision data/chatgpt_decision.json \
  --output jra_classic_prediction_finalized.json \
  --report new_oakes_ai_report_final.md
```

## 完了判定

- GitHub側の処理結果は⑩〜⑫がChatGPT判断待ちのため、最終予想完成とは表示しない。
- ChatGPTの返却JSONは、全頭の総合順位・役割・購入順・購入境界線・印が揃い、馬番の重複や欠落がない場合のみ適用できる。
- 期待値S・穴S・一変大穴・ピコは既存の数値条件を満たさなければ適用できない。未校正確率で期待値S・穴Sを認定しない。
- ①の能力点と順位は変更しない。欠損データを補完・捏造しない。
- 最終化後もデータ不足工程が残る場合は `PARTIAL_EVIDENCE` のままにする。

## 2分目標・実測

2分は目標であり、実レースで120秒以内の成功を確認するまでは達成扱いにしない。手入力レースを実行すると、GitHub Actionsジョブ開始から①〜⑨とChatGPT引き継ぎパケット生成までを計測し、成果物 `jra_pipeline_timing.json` と Actions の Job Summary に記録する。計測には checkout・Python setup・依存関係インストールも含み、成果物アップロードと校正履歴のGit保存は含まない。

- 引き継ぎパケットにはGitHub Actions開始時刻 `started_at_utc` とパケット生成時刻 `machine_handoff_created_at_utc` を記録する。
- `machine_handoff_within_120_seconds` は、JRA取得・①〜⑨・パケット生成までの実測が120秒以内だった場合のみtrue。
- ChatGPTは⑩〜⑫の判断を完了した直後のUTC時刻を `assistant_judgment_completed_at_utc` に記録し、開始・引継ぎ時刻とともに返す。
- 最終化スクリプトはJRA取得開始からChatGPT判断完了までの `full_process_elapsed_seconds` を計算し、120秒以内なら `full_process_within_120_seconds=true` とする。必要な時刻が欠ける場合はfalseではなく未計測とする。
- 時刻の順序逆転（完了時刻が引継ぎ時刻より前）と、実行時点から5分を超える未来時刻は拒否する。これにより、未完了判断や未来時刻を使った不正な短縮計測を防ぐ。
- JRA取得失敗やパケット未生成は、短時間で終了しても達成に数えない。
- 120秒を超えた場合は警告と実測値を残す。工程・全頭・近4走・参考レース・過去対戦レベルを削って短縮しない。
- この仕組みは全工程を計測できるようにした段階であり、実レースでの120秒達成はまだ未検証。複数の実レースで再現性を確認する。
- 実測は対象レース、JRA応答、初回/再利用キャッシュ、出走頭数で変動する。
