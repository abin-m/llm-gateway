#!/usr/bin/env python3
"""Measure the local stack against common use cases and print the results as JSON.

Usage:
    python3 infra/setup_local.py up
    python3 benchmarks/usecases.py [--out results.json]

Each check uses a new key with the default limits, so it sees what a new user sees.
Uses only the Python standard library. Takes about two minutes once the model is loaded.
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import ssl
import statistics
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL = "chat"

# The local stack uses Caddy's self-signed certificate for localhost.
INSECURE = ssl.create_default_context()
INSECURE.check_hostname = False
INSECURE.verify_mode = ssl.CERT_NONE


def read_env(path: Path) -> dict[str, str]:
    env = {}
    for line in path.read_text().splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            env[name.strip()] = value.strip()
    return env


class Stack:
    def __init__(self, env: dict[str, str]) -> None:
        self.public = f"https://localhost:{env['HTTPS_PORT']}"
        self.admin = f"http://127.0.0.1:{env['ADMIN_PORT']}"
        self.master = env["LITELLM_MASTER_KEY"]

    def call(self, url: str, body: dict | None = None, key: str | None = None, stream: bool = False) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data)
        request.add_header("Content-Type", "application/json")
        if key:
            request.add_header("Authorization", f"Bearer {key}")
        start = time.monotonic()
        context = INSECURE if url.startswith("https") else None
        try:
            response = urllib.request.urlopen(request, context=context, timeout=300)
        except urllib.error.HTTPError as error:
            return {
                "status": error.code,
                "seconds": time.monotonic() - start,
                "error": error.read().decode()[:300],
                "headers": dict(error.headers),
            }
        with response:
            if not stream:
                return {"status": response.status, "seconds": time.monotonic() - start, "json": json.load(response)}
            first_token, usage, chunks = None, None, 0
            for raw in response:
                line = raw.decode().strip()
                if not line.startswith("data:") or line == "data: [DONE]":
                    continue
                message = json.loads(line[5:])
                usage = message.get("usage") or usage
                if (message.get("choices") or [{}])[0].get("delta", {}).get("content"):
                    first_token = first_token or time.monotonic() - start
                    chunks += 1
            tokens = (usage or {}).get("completion_tokens", chunks)
            return {
                "status": response.status,
                "seconds": time.monotonic() - start,
                "ttft": first_token,
                "tokens": tokens,
            }

    def new_key(self, **limits: object) -> str:
        result = self.call(
            f"{self.admin}/key/generate", {"key_alias": f"usecases-{time.time_ns()}", **limits}, self.master
        )
        if result["status"] != 200:
            raise SystemExit(f"Key creation failed ({result['status']}): {result.get('error')}")
        return result["json"]["key"]

    def chat(self, key: str, content: str, **params: object) -> dict:
        body = {"model": MODEL, "messages": [{"role": "user", "content": content}], **params}
        return self.call(f"{self.public}/v1/chat/completions", body, key)


def chat_streaming(stack: Stack) -> dict:
    key = stack.new_key()
    body = {
        "model": MODEL,
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": 200,
        "messages": [{"role": "user", "content": "Write 150 words about the sea."}],
    }
    runs = [stack.call(f"{stack.public}/v1/chat/completions", body, key, stream=True) for _ in range(3)]
    return {
        "ttft_s_median": round(statistics.median(r["ttft"] for r in runs), 3),
        "tokens_per_s_median": round(statistics.median(r["tokens"] / (r["seconds"] - r["ttft"]) for r in runs), 1),
    }


def summarise(stack: Stack, words: int) -> dict:
    sentence = "The quarterly report covers revenue, hiring, customer churn and the product roadmap."
    text = " ".join((sentence + " ") * (words // 12 + 1)).split()[:words]
    result = stack.chat(stack.new_key(), "Summarise in three bullet points:\n\n" + " ".join(text), max_tokens=150)
    out = {"status": result["status"], "seconds": round(result["seconds"], 2)}
    if result["status"] == 200:
        out["prompt_tokens"] = result["json"]["usage"]["prompt_tokens"]
    else:
        out["error"] = result["error"][:200]
    return out


def batch_classify(stack: Stack, items: int = 25) -> dict:
    key = stack.new_key()
    start = time.monotonic()
    codes = [
        stack.chat(
            key, f"Classify as billing, bug or other. One word.\nTicket {i}: I was charged twice.", max_tokens=3
        )["status"]
        for i in range(items)
    ]
    rejected = stack.chat(key, "hi", max_tokens=1)
    return {
        "ok": codes.count(200),
        "rejected": len(codes) - codes.count(200),
        "seconds": round(time.monotonic() - start, 1),
        "retry_after": rejected.get("headers", {}).get("Retry-After"),
    }


def json_mode(stack: Stack) -> bool:
    result = stack.chat(
        stack.new_key(),
        "Return the name and city as JSON: 'Alice moved to Cork last year.'",
        max_tokens=60,
        response_format={"type": "json_object"},
    )
    try:
        json.loads(result["json"]["choices"][0]["message"]["content"])
    except (KeyError, ValueError):
        return False
    return True


def tool_call(stack: Stack) -> bool:
    tool = {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Weather for a city",
            "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
        },
    }
    result = stack.chat(stack.new_key(), "What is the weather in Dublin?", tools=[tool], max_tokens=100)
    return result["status"] == 200 and bool(result["json"]["choices"][0]["message"].get("tool_calls"))


def routes(stack: Stack) -> dict:
    key = stack.new_key()
    checks = {
        "/v1/embeddings": {"model": MODEL, "input": "hello"},
        "/v1/responses": {"model": MODEL, "input": "hello"},
        "/v1/completions": {"model": MODEL, "prompt": "hello", "max_tokens": 5},
        "/v1/messages": {"model": MODEL, "max_tokens": 5, "messages": [{"role": "user", "content": "hi"}]},
        "/key/info": None,
    }
    return {path: stack.call(stack.public + path, body, key)["status"] for path, body in checks.items()}


def concurrent(stack: Stack, users: int) -> dict:
    keys = [stack.new_key() for _ in range(users)]
    results: list[dict] = []

    def one_user(key: str) -> None:
        results.append(stack.chat(key, "Write 100 words about the sea.", max_tokens=150))

    threads = [threading.Thread(target=one_user, args=(key,)) for key in keys]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    served = [r for r in results if r["status"] == 200]
    refused = [r for r in results if r["status"] != 200]
    return {
        "served": len(served),
        "refused": len(refused),
        "refused_codes": sorted({r["status"] for r in refused}),
        "slowest_served_s": round(max((r["seconds"] for r in served), default=0), 2),
        "slowest_refusal_s": round(max((r["seconds"] for r in refused), default=0), 3),
    }


DIRECT = """
import json, time, urllib.request as u
body = json.dumps({"model": "qwen2.5:1.5b", "messages": [{"role": "user", "content": "Say OK."}], "max_tokens": 2})
times = []
for _ in range(10):
    t = time.monotonic()
    u.urlopen(u.Request("http://ollama:11434/v1/chat/completions", body.encode(), {"Content-Type": "application/json"}))
    times.append(time.monotonic() - t)
print(sorted(times)[5])
"""


def gateway_overhead(stack: Stack, engine: str) -> dict:
    """Median of 10 short requests, direct to Ollama (from inside LiteLLM's container) and through Caddy."""
    direct = subprocess.run(
        [engine, "exec", "llm-local-litellm-1", "python3", "-c", DIRECT], capture_output=True, text=True, check=False
    )
    key = stack.new_key(rpm_limit=60)
    through = sorted(stack.chat(key, "Say OK.", max_tokens=2)["seconds"] for _ in range(10))
    direct_s = float(direct.stdout) if direct.returncode == 0 else None
    return {
        "direct_median_s": direct_s and round(direct_s, 3),
        "gateway_median_s": round(through[5], 3),
        "added_ms": direct_s and round((through[5] - direct_s) * 1000),
    }


def environment(engine: str) -> dict:
    images = [
        line.split("image:")[1].strip() for line in (ROOT / "compose.yaml").read_text().splitlines() if "image:" in line
    ]
    info = subprocess.run([engine, "info", "--format", "json"], capture_output=True, text=True, check=False)
    engine_info = {}
    if info.returncode == 0 and engine == "podman":
        host = json.loads(info.stdout)["host"]
        engine_info = {"cpus": host["cpus"], "memory_gb": round(host["memTotal"] / 1024**3, 1)}
    return {
        "date": time.strftime("%Y-%m-%d"),
        "host": f"{platform.system()} {platform.machine()}",
        "engine": engine,
        **engine_info,
        "images": sorted(set(images)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env.local")
    parser.add_argument("--out", type=Path, help="also write the JSON here")
    args = parser.parse_args()

    stack = Stack(read_env(args.env_file))
    engine = "podman" if shutil.which("podman") else "docker"
    stack.chat(stack.new_key(), "hi", max_tokens=1)  # load the model, so the first check is not a cold start

    results = {
        "environment": environment(engine),
        "chat_streaming": chat_streaming(stack),
        **{f"summarise_{words}_words": summarise(stack, words) for words in (300, 1500, 3000, 5500)},
        "batch_classify_25": batch_classify(stack),
        "json_mode": json_mode(stack),
        "tool_call": tool_call(stack),
        "routes": routes(stack),
        **{f"concurrent_{users}_users": concurrent(stack, users) for users in (2, 4, 8)},
        "gateway_overhead": gateway_overhead(stack, engine),
    }
    text = json.dumps(results, indent=2)
    print(text)
    if args.out:
        args.out.write_text(text + "\n")


if __name__ == "__main__":
    main()
