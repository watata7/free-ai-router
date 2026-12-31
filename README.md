# free-ai-router

A tiny, stdlib-only Python tool that calls free-tier AI APIs
(OpenAI-compatible `/chat/completions`) in priority order and
automatically fails over to the next provider on rate limits (429),
auth errors, or outages.

Built for light work — summaries, drafts, routine checks, idea
generation — without burning your main ChatGPT / Claude / Codex quota.

[日本語README](README.ja.md)

## Providers (failover order)

| # | Provider | Free tier | Card | Data note |
|---|---|---|---|---|
| 1 | OpenAI (optional) | ChatGPT Pro API-credit grant, if your plan includes it | No | API traffic is not used for training by default |
| 2 | Groq | ~30 RPM / 1,000 RPD | No | No retention by default |
| 3 | Cloudflare Workers AI | 10,000 neurons/day | Mostly no | States it does not train on your data |
| 4 | Google AI Studio (Gemini) | Model-dependent | No | **Free-tier inputs/outputs may be used to improve products and human-reviewed. Don't send anything confidential** |
| 5 | OpenRouter (`:free`) | 20 RPM / 50 RPD | No | Depends on the underlying provider; ZDR available |

Optional, disabled by default: Z.AI GLM Flash, NVIDIA NIM.

Only providers whose free tiers could be verified on official pages
(checked 2026-12-12) are enabled. Free-tier terms change often —
re-check each provider's `source_url` / `verified` fields in
`providers.json` about once a month.

### `--light` mode (OpenAI data sharing)

If you enable Data Sharing on a dedicated OpenAI project, OpenAI
grants complimentary daily tokens (small models ~10M/day, large
models ~1M/day, reset 00:00 UTC; eligibility varies). `ask --light`
tries that project first, then falls back to normal routing.

**Inputs/outputs sent through a data-shared project are shared with
OpenAI for model improvement. Never send secrets, personal data, or
non-public project content with `--light`.** Normal `ask` never
touches the shared project. A request that would exceed the daily
quota is billed in full at normal rates.

## Setup

1. Get keys from the providers you want (`python3 router.py list`
   prints signup URLs).
2. Put keys in `~/.free-ai.env` (never commit them):

   ```
   OPENAI_API_KEY=...
   OPENAI_SHARED_API_KEY=...   # only if you use --light
   GROQ_API_KEY=...
   CLOUDFLARE_API_TOKEN=...
   CLOUDFLARE_ACCOUNT_ID=...
   GEMINI_API_KEY=...
   OPENROUTER_API_KEY=...
   ```

   `chmod 600 ~/.free-ai.env`
3. Verify connectivity: `python3 router.py check`

## Usage

```bash
python3 router.py list
python3 router.py check
python3 router.py ask "Summarize this in 3 lines: ..."
python3 router.py ask --light "Summarize this public article: ..."
python3 router.py ask --provider groq "hello"
python3 router.py compare "Why is breath white in winter? Answer in 2 sentences"
```

As a library:

```python
from router import chat
r = chat([{"role": "user", "content": "hello"}])
print(r["text"], r["provider"], r["model"])
```

## Notes

- Standard library only. Python 3.9+.
- Fails over on 401/403/404/408/409/429/5xx, next model first, then
  next provider.
- Usage log (`usage.jsonl`) records provider/model/status/token
  counts only — never prompts or keys.
- Provider quirks (e.g. `max_completion_tokens` vs `max_tokens`,
  rejected custom `temperature`) are absorbed via per-provider
  settings in `providers.json`.
- Don't use multiple accounts to evade free-tier limits; that can
  violate provider terms.

## Tests

```bash
python3 test_router.py   # offline, mock servers
```

## License

MIT
