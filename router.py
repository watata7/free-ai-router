#!/usr/bin/env python3
"""free-ai-router: call free-tier AI APIs (OpenAI-compatible) with failover.

Stdlib only. Keys come from environment variables or ~/.free-ai.env
(KEY=VALUE lines, keep that file chmod 600). Keys are never logged.

Usage:
  python3 router.py list
  python3 router.py check [--provider ID]
  python3 router.py ask "prompt" [--provider ID] [--model ID] [--light]
                                  [--system TEXT] [--temperature 0.7]
                                  [--max-tokens 1024] [--json]
  --light: non-sensitive light work only. Tries the data-shared OpenAI
           project first (free daily tokens; inputs/outputs are shared
           with OpenAI for model improvement), then normal failover.
  python3 router.py compare "prompt" [--providers groq,google] [--json]

As a library:
  from router import chat
  result = chat([{"role": "user", "content": "hello"}])
  print(result["text"], result["provider"], result["model"])
"""

import argparse
import concurrent.futures
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("FREE_AI_CONFIG", HERE / "providers.json"))
ENV_PATH = Path(os.environ.get("FREE_AI_ENV", Path.home() / ".free-ai.env"))
USAGE_PATH = Path(os.environ.get("FREE_AI_USAGE", HERE / "usage.jsonl"))

FAILOVER_STATUSES = {401, 403, 404, 408, 409, 429, 500, 502, 503, 504}


def load_env_file(path=ENV_PATH):
    """Load KEY=VALUE lines into os.environ without overriding existing vars."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def load_providers(path=None, include_manual=False):
    data = json.loads(Path(path or CONFIG_PATH).read_text(encoding="utf-8"))
    providers = [p for p in data.get("providers", []) if p.get("enabled", True)]
    if not include_manual:
        # manual_only providers (e.g. the data-shared OpenAI project) are
        # never picked by default routing; only --light / --provider use them.
        providers = [p for p in providers if not p.get("manual_only")]
    return sorted(providers, key=lambda p: p.get("priority", 999))


def provider_key(provider):
    env_name = provider.get("api_key_env", "")
    return os.environ.get(env_name, "").strip() if env_name else ""


def resolve_base_url(provider):
    """Expand {ENV_VAR} placeholders (e.g. Cloudflare account id)."""
    url = provider["base_url"].rstrip("/")
    while "{" in url and "}" in url:
        start, end = url.index("{"), url.index("}")
        var = url[start + 1 : end]
        value = os.environ.get(var, "").strip()
        if not value:
            return None
        url = url[:start] + value + url[end + 1 :]
    return url


def model_ids(provider):
    ids = []
    for m in provider.get("models", []):
        ids.append(m["id"] if isinstance(m, dict) else m)
    return ids


def build_payload(provider, model_id, messages, temperature, max_tokens):
    """Build a chat-completions payload, honoring per-provider quirks.

    OpenAI's current models reject the deprecated max_tokens field (use
    max_completion_tokens, which also budgets reasoning tokens) and can
    reject a custom temperature, so providers can opt into those via
    config: max_tokens_field, omit_temperature, min_completion_tokens.
    """
    payload = {"model": model_id, "messages": messages}
    if not provider.get("omit_temperature"):
        payload["temperature"] = temperature
    field = provider.get("max_tokens_field", "max_tokens")
    floor = provider.get("min_completion_tokens", 0)
    payload[field] = max(max_tokens, floor)
    payload.update(provider.get("extra_payload", {}))
    return payload


def _request(method, url, key, payload=None, timeout=60):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("Authorization", f"Bearer {key}")
    req.add_header("Content-Type", "application/json")
    # Some providers (Cloudflare) reject the default Python-urllib UA.
    req.add_header("User-Agent", "free-ai-router/1.0")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8"))
        except Exception:
            detail = {}
        return e.code, detail
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return 0, {"error": {"message": str(e)}}


def log_usage(record):
    try:
        with open(USAGE_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def chat(messages, provider_id=None, model=None, temperature=0.7,
         max_tokens=1024, timeout=60, light=False):
    """Try providers in priority order; fail over on 429/5xx/auth errors.

    light=True is for NON-SENSITIVE light work only: it tries manual_only
    providers first (the data-shared OpenAI project, whose inputs/outputs
    OpenAI may use for model improvement in exchange for free daily
    tokens), then falls through to the normal providers.

    Returns dict: text, provider, model, usage, attempts.
    Raises RuntimeError if every configured provider fails.
    """
    load_env_file()
    if provider_id:
        providers = [p for p in load_providers(include_manual=True)
                     if p["id"] == provider_id]
        if not providers:
            raise RuntimeError(f"unknown provider: {provider_id}")
    elif light:
        manual = [p for p in load_providers(include_manual=True)
                  if p.get("manual_only")]
        providers = manual + load_providers()
    else:
        providers = load_providers()

    attempts = []
    for provider in providers:
        key = provider_key(provider)
        if not key:
            attempts.append({"provider": provider["id"], "skipped": "no key"})
            continue
        base = resolve_base_url(provider)
        if not base:
            attempts.append({"provider": provider["id"], "skipped": "missing env for base_url"})
            continue
        candidates = [model] if model else model_ids(provider)
        if not candidates:
            attempts.append({"provider": provider["id"], "skipped": "no models configured"})
            continue
        for model_id in candidates:
            payload = build_payload(provider, model_id, messages,
                                    temperature, max_tokens)
            started = time.time()
            status, data = _request("POST", base + "/chat/completions", key,
                                    payload, timeout=timeout)
            elapsed = round(time.time() - started, 2)
            if status == 200:
                try:
                    text = data["choices"][0]["message"]["content"]
                except (KeyError, IndexError, TypeError):
                    attempts.append({"provider": provider["id"], "model": model_id,
                                     "status": status, "error": "unexpected response shape"})
                    continue
                usage = data.get("usage", {})
                log_usage({"ts": int(time.time()), "provider": provider["id"],
                           "model": model_id, "status": 200, "sec": elapsed,
                           "usage": usage})
                return {"text": text, "provider": provider["id"],
                        "model": model_id, "usage": usage, "attempts": attempts}
            err = ""
            if isinstance(data, dict):
                err = str(data.get("error", {}).get("message", ""))[:200]
            attempts.append({"provider": provider["id"], "model": model_id,
                             "status": status, "error": err})
            log_usage({"ts": int(time.time()), "provider": provider["id"],
                       "model": model_id, "status": status, "sec": elapsed})
            if status not in FAILOVER_STATUSES:
                # e.g. 400 bad request: another provider may still accept it,
                # but stop trying more models on this provider.
                break
    raise RuntimeError("all providers failed: " + json.dumps(attempts, ensure_ascii=False))


def compare(messages, provider_ids=None, temperature=0.2,
            max_tokens=1024, timeout=90):
    """Ask every configured provider the same thing, in parallel.

    For cross-checking: agreement across providers is a weak signal of
    correctness; disagreement flags what needs verification.
    Returns list of dicts: provider, ok, text/model/sec/usage or error.
    """
    load_env_file()
    providers = load_providers()
    if provider_ids:
        wanted = set(provider_ids)
        providers = [p for p in providers if p["id"] in wanted]

    def ask_one(provider):
        started = time.time()
        try:
            r = chat(messages, provider_id=provider["id"],
                     temperature=temperature, max_tokens=max_tokens,
                     timeout=timeout)
            return {"provider": provider["id"], "ok": True,
                    "model": r["model"], "text": r["text"],
                    "sec": round(time.time() - started, 2),
                    "usage": r["usage"]}
        except RuntimeError as e:
            return {"provider": provider["id"], "ok": False,
                    "error": str(e)[:300],
                    "sec": round(time.time() - started, 2)}

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(providers))) as ex:
        return list(ex.map(ask_one, providers))


def check(provider_id=None, timeout=30):
    """GET /models for each provider that has a key. Returns list of dicts."""
    load_env_file()
    results = []
    for provider in load_providers(include_manual=True):
        if provider_id and provider["id"] != provider_id:
            continue
        key = provider_key(provider)
        if not key:
            results.append({"provider": provider["id"], "ok": False, "reason": "no key"})
            continue
        base = resolve_base_url(provider)
        if not base:
            results.append({"provider": provider["id"], "ok": False,
                            "reason": "missing env for base_url"})
            continue
        status, data = _request("GET", base + "/models", key, timeout=timeout)
        if status == 405 and model_ids(provider):
            # Some OpenAI-compatible gateways (Cloudflare) have no GET /models.
            # Fall back to a 1-token chat ping to verify the key.
            payload = build_payload(
                provider, model_ids(provider)[0],
                [{"role": "user", "content": "ping"}], 0.7, 1)
            status, data = _request("POST", base + "/chat/completions", key,
                                    payload, timeout=timeout)
            results.append({"provider": provider["id"], "ok": status == 200,
                            "status": status, "models_visible": "n/a (chat ping)"})
            continue
        count = len(data.get("data", [])) if isinstance(data, dict) else 0
        results.append({"provider": provider["id"], "ok": status == 200,
                        "status": status, "models_visible": count})
    return results


def cmd_list(_args):
    load_env_file()
    for p in load_providers(include_manual=True):
        key = "key OK" if provider_key(p) else "no key"
        print(f"[{p.get('priority', '?')}] {p['id']}  {p.get('name', '')}  ({key})")
        print(f"    base: {p['base_url']}")
        print(f"    models: {', '.join(model_ids(p)) or '(none)'}")
        if p.get("limits"):
            print(f"    limits: {p['limits']}")
        if p.get("signup_url"):
            print(f"    signup: {p['signup_url']}")
    return 0


def cmd_check(args):
    for r in check(args.provider):
        mark = "OK " if r["ok"] else "NG "
        extra = r.get("reason") or f"status={r.get('status')} models={r.get('models_visible')}"
        print(f"{mark} {r['provider']}: {extra}")
    return 0


def cmd_ask(args):
    messages = []
    if args.system:
        messages.append({"role": "system", "content": args.system})
    messages.append({"role": "user", "content": args.prompt})
    try:
        result = chat(messages, provider_id=args.provider, model=args.model,
                      temperature=args.temperature, max_tokens=args.max_tokens,
                      light=args.light)
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(result["text"])
        print(f"\n-- {result['provider']} / {result['model']}", file=sys.stderr)
    return 0


def cmd_compare(args):
    messages = []
    if args.system:
        messages.append({"role": "system", "content": args.system})
    messages.append({"role": "user", "content": args.prompt})
    provider_ids = args.providers.split(",") if args.providers else None
    results = compare(messages, provider_ids=provider_ids,
                      temperature=args.temperature, max_tokens=args.max_tokens)
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0
    for r in results:
        if r["ok"]:
            print(f"=== {r['provider']} / {r['model']} ({r['sec']}s) ===")
            print(r["text"].strip())
        else:
            print(f"=== {r['provider']} FAILED ({r['sec']}s) ===")
            print(r["error"])
        print()
    return 0 if any(r["ok"] for r in results) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    p_check = sub.add_parser("check")
    p_check.add_argument("--provider")
    p_ask = sub.add_parser("ask")
    p_ask.add_argument("prompt")
    p_ask.add_argument("--provider")
    p_ask.add_argument("--model")
    p_ask.add_argument("--light", action="store_true",
                       help="non-sensitive light work: data-shared free "
                            "daily tokens first (inputs/outputs shared "
                            "with OpenAI), then normal failover")
    p_ask.add_argument("--system")
    p_ask.add_argument("--temperature", type=float, default=0.7)
    p_ask.add_argument("--max-tokens", type=int, default=1024)
    p_ask.add_argument("--json", action="store_true")
    p_cmp = sub.add_parser("compare")
    p_cmp.add_argument("prompt")
    p_cmp.add_argument("--providers", help="comma-separated provider ids (default: all)")
    p_cmp.add_argument("--system")
    p_cmp.add_argument("--temperature", type=float, default=0.2)
    p_cmp.add_argument("--max-tokens", type=int, default=1024)
    p_cmp.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    return {"list": cmd_list, "check": cmd_check, "ask": cmd_ask,
            "compare": cmd_compare}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
