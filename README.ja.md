# free-ai-router

無料枠のAI API（OpenAI互換 `/chat/completions`）を優先順に試し、
上限（429）や障害で自動的に次のプロバイダーへ切り替える、
標準ライブラリのみの小さなPythonツール。

要約・下書き・定型チェック・題材案出しなどの軽作業を、
ChatGPT / Claude / Codex の上限を消費せずに回すためのもの。

## 採用プロバイダー（優先順）

| # | プロバイダー | 無料枠 | カード | データ注意 |
|---|---|---|---|---|
| 1 | OpenAI（任意） | ChatGPT Pro特典APIクレジット（プランに含まれる場合） | 不要 | API入出力は学習利用なしがデフォルト |
| 2 | Groq | 30 RPM / 1,000 RPD 目安 | 不要 | デフォルト保持なし |
| 3 | Cloudflare Workers AI | 10,000 neurons/日 | 基本不要 | 学習利用しないと公式明記 |
| 4 | Google AI Studio (Gemini) | モデル別 | 不要 | **無料枠の入出力は製品改善・人手レビュー対象。機密は送らない** |
| 5 | OpenRouter (:free) | 20 RPM / 50 RPD | 不要 | 実推論プロバイダ次第。ZDR設定可 |

任意（デフォルト無効）: Z.AI GLM Flash、NVIDIA NIM。

公式ページで裏取りできた無料枠だけを有効化している（確認日
2026-12-12）。無料枠の条件は変わるので、月1回程度
`providers.json` の `source_url` / `verified` を見直すこと。

### `--light` モード（OpenAI Data Sharing）

専用プロジェクトで Data Sharing をONにすると、無料トークン枠
（小型モデル1日1,000万・大型モデル1日100万、UTC 0時リセット。
対象可否は組織による）が付く。`ask --light` はそのプロジェクトを
先に試し、失敗したら通常ルーティングへ落ちる。

**共有プロジェクトの入出力はOpenAIのモデル改善に使われるので、
秘密・個人情報・非公開プロジェクトの中身は `--light` に送らない。**
通常の `ask` は共有プロジェクトを経由しない。枠を超える
リクエストは丸ごと通常料金になる。

## セットアップ

1. 各プロバイダーでキーを取得（`python3 router.py list` に登録URL）。
2. キーは `~/.free-ai.env` に置く（リポジトリに貼らない）:

   ```
   OPENAI_API_KEY=...
   OPENAI_SHARED_API_KEY=...   # --light を使う場合のみ
   GROQ_API_KEY=...
   CLOUDFLARE_API_TOKEN=...
   CLOUDFLARE_ACCOUNT_ID=...
   GEMINI_API_KEY=...
   OPENROUTER_API_KEY=...
   ```

   `chmod 600 ~/.free-ai.env`
3. 疎通確認: `python3 router.py check`

## 使い方

```bash
python3 router.py list
python3 router.py check
python3 router.py ask "この文章を3行で要約して: ..."
python3 router.py ask --light "この公開記事を3行で要約して: ..."
python3 router.py ask --provider groq "hello"
python3 router.py compare "冬に息が白くなる理由を2文で"
```

ライブラリとして:

```python
from router import chat
r = chat([{"role": "user", "content": "hello"}])
print(r["text"], r["provider"], r["model"])
```

## 仕様・注意

- 標準ライブラリのみ。Python 3.9+。
- 401/403/404/408/409/429/5xx で次のモデル→次のプロバイダーへ
  自動フェイルオーバー。
- 使用ログ `usage.jsonl` はプロバイダー・モデル・ステータス・
  トークン数のみ。プロンプト本文とキーは記録しない。
- プロバイダーごとの癖（`max_completion_tokens` / `max_tokens`、
  カスタム `temperature` 拒否等）は `providers.json` の設定で吸収。
- 複数アカウントでの無料枠回避は各社規約違反になり得るのでしない。

## テスト

```bash
python3 test_router.py   # オフライン、モックサーバー
```

## ライセンス

MIT
