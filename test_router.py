#!/usr/bin/env python3
"""Offline tests: mock OpenAI-compatible servers, verify failover."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

os.environ["TEST_KEY_A"] = "key-a"
os.environ["TEST_KEY_B"] = "key-b"
os.environ["FREE_AI_USAGE"] = "/tmp/free-ai-router-test-usage.jsonl"

import router


def make_server(status, text=None, captured=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            if captured is not None:
                captured.append(json.loads(raw))
            assert self.headers.get("Authorization", "").startswith("Bearer ")
            if status == 200:
                body = {"choices": [{"message": {"content": text}}],
                        "usage": {"total_tokens": 10}}
            else:
                body = {"error": {"message": "rate limited"}}
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            data = json.dumps({"data": [{"id": "m1"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main():
    limited = make_server(429)
    ok = make_server(200, "hello from B")
    config = {"providers": [
        {"id": "a", "priority": 1, "api_key_env": "TEST_KEY_A",
         "base_url": f"http://127.0.0.1:{limited.server_port}/v1",
         "models": ["model-a"]},
        {"id": "b", "priority": 2, "api_key_env": "TEST_KEY_B",
         "base_url": f"http://127.0.0.1:{ok.server_port}/v1",
         "models": [{"id": "model-b"}]},
        {"id": "nokey", "priority": 3, "api_key_env": "TEST_KEY_MISSING",
         "base_url": "http://127.0.0.1:9/v1", "models": ["m"]},
    ]}
    cfg_path = "/tmp/free-ai-router-test-providers.json"
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(config, f)
    router.CONFIG_PATH = cfg_path

    result = router.chat([{"role": "user", "content": "hi"}])
    assert result["text"] == "hello from B", result
    assert result["provider"] == "b", result
    assert result["attempts"][0]["status"] == 429, result
    print("failover 429 -> next provider: OK")

    checks = router.check()
    by_id = {c["provider"]: c for c in checks}
    assert by_id["a"]["ok"] and by_id["b"]["ok"], checks
    assert not by_id["nokey"]["ok"], checks
    print("check /models + missing key: OK")

    try:
        router.chat([{"role": "user", "content": "hi"}], provider_id="a")
        raise AssertionError("should have raised")
    except RuntimeError:
        print("single provider failure raises: OK")

    results = router.compare([{"role": "user", "content": "hi"}],
                             provider_ids=["a", "b"])
    by_id = {r["provider"]: r for r in results}
    assert not by_id["a"]["ok"], results
    assert by_id["b"]["ok"] and by_id["b"]["text"] == "hello from B", results
    print("compare parallel + partial failure: OK")

    # OpenAI-style payload: max_completion_tokens, no temperature, floor.
    captured = []
    openai_like = make_server(200, "hello from OpenAI", captured)
    os.environ["TEST_KEY_OPENAI"] = "key-openai"
    config = {"providers": [
        {"id": "openai", "priority": 1, "api_key_env": "TEST_KEY_OPENAI",
         "base_url": f"http://127.0.0.1:{openai_like.server_port}/v1",
         "models": ["gpt-6.1-terra"],
         "max_tokens_field": "max_completion_tokens",
         "omit_temperature": True, "min_completion_tokens": 4096},
    ]}
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(config, f)
    result = router.chat([{"role": "user", "content": "hi"}],
                         provider_id="openai", max_tokens=1024)
    assert result["text"] == "hello from OpenAI", result
    payload = captured[0]
    assert payload["max_completion_tokens"] == 4096, payload
    assert "max_tokens" not in payload, payload
    assert "temperature" not in payload, payload
    print("openai payload style: OK")
    openai_like.shutdown()

    # manual_only (data-shared) providers: excluded by default, first on light.
    shared = make_server(200, "hello from shared")
    normal = make_server(200, "hello from normal")
    os.environ["TEST_KEY_SHARED"] = "key-shared"
    config = {"providers": [
        {"id": "normal", "priority": 1, "api_key_env": "TEST_KEY_A",
         "base_url": f"http://127.0.0.1:{normal.server_port}/v1",
         "models": ["model-normal"]},
        {"id": "shared", "priority": 0, "api_key_env": "TEST_KEY_SHARED",
         "base_url": f"http://127.0.0.1:{shared.server_port}/v1",
         "models": ["model-shared"], "manual_only": True},
    ]}
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(config, f)
    result = router.chat([{"role": "user", "content": "hi"}])
    assert result["provider"] == "normal", result
    result = router.chat([{"role": "user", "content": "hi"}], light=True)
    assert result["provider"] == "shared", result
    result = router.chat([{"role": "user", "content": "hi"}],
                         provider_id="shared")
    assert result["provider"] == "shared", result
    print("manual_only default-excluded / light-first: OK")
    shared.shutdown()
    normal.shutdown()

    limited.shutdown()
    ok.shutdown()
    print("all tests passed")


if __name__ == "__main__":
    main()
