# JRA access test

最終確認: 2026-12-22 (UTC+9)

## 結果

GitHub Actions の ubuntu-latest 実行環境から、以下のJRA公式ページへHTTPSアクセスを試しました。

- JRA公式のJRADB月別検索入口
- JRA公式の既知レース結果URL
- JRA公式英語版のレース結果ページ
- JRA公式FAQページ

いずれもHTTP 403 Forbiddenとなりました。JRA側がこの実行環境からのアクセスを拒否しているため、現状のGitHub Actionsだけでは公式データの自動取得を開始できません。

## 大事な点

- GitHub Actions自体は起動し、Python依存関係の導入と診断プログラム実行は成功しました。
- ただし、JRAのレースデータは1件も取得できていません。
- 403を回避するための偽装・制限回避は行いません。
- JRA公式情報を維持するには、日本国内の通常のブラウザ/ネットワークから取得する経路を別途検証する必要があります。

診断結果JSONはGitHub Actionsの「jra-official-source-probe」artifactに保存されます。