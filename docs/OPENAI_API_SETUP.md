# OpenAI API 接続設定

手入力レースの最終判断（工程⑩〜⑫）には OpenAI API の認証が必要です。ChatGPTのログイン情報やChatGPTの月額プランではなく、OpenAI API Platformで発行したAPIキーを使用します。

## 1. APIキーを発行

[OpenAI API Keys](https://platform.openai.com/api-keys) を開き、APIキーを新規作成してコピーします。キーは通常 `sk-` または `sk-proj-` で始まります。

## 2. GitHub Secretへ登録

[keiba-ai-data の Actions secrets](https://github.com/juhw2258/keiba-ai-data/settings/secrets/actions) を開き、Repository secrets の `OPENAI_API_KEY` を追加または更新します。

- Name: `OPENAI_API_KEY`
- Secret: 発行したAPIキーの文字列だけ

説明文、日本語、引用符、`OPENAI_API_KEY=` という項目名、前後の空白は入力しません。APIキーをチャットやIssueへ貼り付けないでください。

## 3. 接続テスト

[Actions](https://github.com/juhw2258/keiba-ai-data/actions/workflows/openai-api-smoke.yml) を開き、`OpenAI API live smoke test` の Run workflow を実行します。

`OpenAI Responses API smoke test: PASS` と表示されれば、キー・モデル・構造化JSON応答の実通信テストが成功です。失敗した場合はログのエラーを確認してください。APIキーの値そのものはログへ出力しません。

## 注意

API利用料はChatGPTの月額料金とは別です。API Platform側でBilling/利用上限を設定してください。
