# keiba-ai-data

JRA公式サイトの公開情報を使う競馬データ取得基盤の検証リポジトリです。

## 現在の状態

- [x] GitHub Actions の実行環境を追加
- [x] JRA公式ページのアクセス診断プログラムを追加
- [x] GitHub Actions上で診断プログラムが動作することを確認
- [x] JRA公式ページへのアクセス結果を確認
- [ ] JRA公式データの自動取得
- [ ] 全出走馬の近4走取得・重複レース統合
- [ ] 参考レース上位3頭の次走追跡
- [ ] キャッシュと差分更新

## 現在の障害

GitHub Actionsの実行環境からJRA公式ページへのアクセスがHTTP 403 Forbiddenとなりました。現状のままではJRAデータを取得できません。詳細は docs/JRA_ACCESS_TEST.md を参照してください。

## 実行

GitHub の Actions から JRA official source probe を選び、Run workflow で手動実行できます。診断結果は jra-official-source-probe artifact に保存されます。

## 方針

JRA公式データのみを対象にします。第三者競馬サイトや有料データサービスへの切り替えは行いません。403を偽装等で回避せず、通常の国内アクセス経路を別途検証します。