"""Checks from infra/TESTING.md, run against the local stack. Section numbers match that file.

Tests run in file order. The restart test stops and starts the stack, so it comes last.
"""

from __future__ import annotations

import http.client
import json
import subprocess
import sys
import threading
from datetime import datetime, timezone

import pytest
from conftest import FALLBACKS, INSECURE, MODEL, MODELS, ROOT, Response, Stack, request, setup_local

LONG_CHAT = "Write 200 words about the sea."


def parallel(calls: list) -> list[Response]:
    """Run the calls at the same time and return their responses."""
    results: list[Response] = []
    threads = [threading.Thread(target=lambda c=call: results.append(c())) for call in calls]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def words(count: int) -> str:
    sentence = "The quarterly report covers revenue, hiring, customer churn and the product roadmap. "
    return " ".join((sentence * (count // 12 + 1)).split()[:count])


# 1. Services start


def test_services_up(stack: Stack) -> None:
    out = stack.compose("ps", "-a", "--format", "json").stdout.strip()
    rows = json.loads(out) if out.startswith("[") else [json.loads(line) for line in out.splitlines()]
    services = {row["Service"]: row for row in rows}
    for name in ("caddy", "litellm", "ollama", "db"):
        assert services[name]["State"] == "running", name
    for name in ("litellm", "db"):
        assert services[name]["Health"] == "healthy", name
    assert services["ollama-pull"]["State"] == "exited"
    assert services["ollama-pull"]["ExitCode"] == 0


def test_no_restarts(stack: Stack) -> None:
    engine = setup_local.find_compose()[0]
    for container in stack.compose("ps", "-q").stdout.split():
        restarts = subprocess.run(
            [engine, "inspect", "--format", "{{.Name}} {{.RestartCount}}", container],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        assert restarts[1] == "0", restarts[0]


# 3. API


def test_list_models(stack: Stack) -> None:
    response = request(f"{stack.public}/v1/models", key=stack.new_key())
    assert response.status == 200
    # A new key can call every model its profile serves, fallbacks included.
    expected = MODELS + FALLBACKS if stack.env.get("MODEL_PROFILE") == "gpu" else MODELS
    assert sorted(model["id"] for model in response.json()["data"]) == sorted(expected)


@pytest.mark.parametrize("model", ["chat", "chat-small"])
def test_chat(stack: Stack, model: str) -> None:
    response = stack.chat(stack.new_key(), "Hello", max_tokens=20, model=model)
    assert response.status == 200
    assert response.json()["choices"][0]["message"]["content"]


def test_embeddings(stack: Stack) -> None:
    response = request(f"{stack.public}/v1/embeddings", {"model": "embed", "input": "hello"}, stack.new_key())
    assert response.status == 200, response.body[:300]
    assert len(response.json()["data"][0]["embedding"]) > 0


def test_streaming(stack: Stack) -> None:
    response = stack.chat(stack.new_key(), "Hello", max_tokens=20, stream=True)
    assert response.status == 200
    lines = [line for line in response.body.decode().splitlines() if line.startswith("data:")]
    assert len(lines) > 2
    assert lines[-1] == "data: [DONE]"


def test_chat_falls_back_to_ollama(stack: Stack) -> None:
    if stack.env.get("MODEL_PROFILE") != "gpu":
        pytest.skip("only the gpu profile has fallbacks")
    # With vLLM running, stop it for this test. Without it, every chat already falls back.
    running = bool(stack.compose("ps", "-q", "vllm-chat").stdout.strip())
    if running:
        stack.compose("stop", "vllm-chat")
    try:
        response = stack.chat(stack.new_key(), "hi", max_tokens=5)
        assert response.status == 200, response.body[:300]
        headers = {name.lower(): value for name, value in response.headers.items()}
        assert headers["x-litellm-model-api-base"] == "http://ollama:11434"
    finally:
        if running:
            stack.compose("up", "-d", "--wait", "--no-deps", "vllm-chat")


# 4. Authentication


@pytest.mark.parametrize("key", [None, "sk-wrong"], ids=["no key", "wrong key"])
def test_bad_key_refused(stack: Stack, key: str | None) -> None:
    assert request(f"{stack.public}/v1/models", key=key).status == 401


def test_deleted_key_refused(stack: Stack) -> None:
    key = stack.new_key()
    assert request(f"{stack.public}/v1/models", key=key).status == 200
    assert request(f"{stack.admin}/key/delete", {"keys": [key]}, stack.master).status == 200
    assert request(f"{stack.public}/v1/models", key=key).status == 401


def test_key_limited_to_its_models(stack: Stack) -> None:
    key = stack.new_key(models=["chat-small", "chat-small-fallback"])
    assert stack.chat(key, "hi", max_tokens=1, model="chat-small").status == 200
    assert stack.chat(key, "hi", max_tokens=1, model="chat").status in (401, 403)


# 5. Only inference is public


@pytest.mark.parametrize("path", ["/ui", "/docs", "/health", "/spend/logs", "/v1/completions", "/v1/responses"])
def test_admin_route_hidden(stack: Stack, path: str) -> None:
    assert request(stack.public + path, key=stack.master).status == 404


def test_key_generate_hidden(stack: Stack) -> None:
    assert request(f"{stack.public}/key/generate", {}, stack.master).status == 404


# 6. Key limits


def test_default_limits(stack: Stack) -> None:
    response = request(f"{stack.admin}/key/generate", {}, stack.master)
    assert response.status == 200
    key = response.json()
    stack.keys.append(key["key"])
    assert key["models"] == ["standard"]
    assert (key["rpm_limit"], key["tpm_limit"], key["max_parallel_requests"]) == (20, 20000, 1)
    expires = datetime.fromisoformat(key["expires"].replace("Z", "+00:00"))
    days = (expires - datetime.now(timezone.utc)).total_seconds() / 86400
    assert 29.9 < days < 30.1


def test_ceiling_enforced(stack: Stack) -> None:
    assert request(f"{stack.admin}/key/generate", {"rpm_limit": 1000}, stack.master).status == 400


def test_requests_per_minute(stack: Stack) -> None:
    key = stack.new_key()
    codes = [stack.chat(key, "hi", max_tokens=1).status for _ in range(22)]
    assert codes == [200] * 20 + [429] * 2


def test_one_request_at_a_time(stack: Stack) -> None:
    key = stack.new_key()
    codes = [r.status for r in parallel([lambda: stack.chat(key, LONG_CHAT, max_tokens=300)] * 2)]
    assert sorted(codes) == [200, 429]


def test_overload_refused(stack: Stack) -> None:
    if stack.vllm_down():
        pytest.skip("vLLM is not running")
    # Fill chat and its fallback, if the profile has one, then send three more.
    served = stack.parallel_limit("chat") + stack.parallel_limit("chat-fallback")
    keys = [stack.new_key() for _ in range(served + 3)]
    results = parallel([lambda k=key: stack.chat(k, LONG_CHAT, max_tokens=300) for key in keys])
    assert sorted(r.status for r in results) == [200] * served + [429] * 3
    assert max(r.seconds for r in results if r.status == 429) < 5


def test_reply_length_capped(stack: Stack) -> None:
    # No max_tokens: the model's default of 1024 must stop the reply.
    essay = "Write a 3000-word essay on the history of shipping, with many sections."
    response = stack.chat(stack.new_key(), essay, temperature=0)
    assert response.status == 200
    reply = response.json()
    assert reply["choices"][0]["finish_reason"] == "length"
    assert reply["usage"]["completion_tokens"] <= 1024


def test_oversized_reply_refused(stack: Stack) -> None:
    response = stack.chat(stack.new_key(), "hi", max_tokens=100000)
    assert response.status == 429
    assert response.seconds < 5


def test_context_set(stack: Stack) -> None:
    assert stack.chat(stack.new_key(), "hi", max_tokens=1).status == 200
    assert "8192" in stack.compose("exec", "-T", "ollama", "ollama", "ps").stdout


def test_full_context_prompt_accepted(stack: Stack) -> None:
    response = stack.chat(stack.new_key(), "Summarise in three bullet points:\n\n" + words(5500), max_tokens=20)
    assert response.status == 200, response.body[:300]


def test_long_prompt_refused(stack: Stack) -> None:
    if stack.vllm_down():
        pytest.skip("vLLM is not running, so the client gets the connection error")
    # The master key has no token limit, so the context check is the one that applies.
    body = {"model": MODEL, "max_tokens": 5, "messages": [{"role": "user", "content": "word " * 9000}]}
    response = request(f"{stack.admin}/v1/chat/completions", body, stack.master)
    assert response.status == 400
    assert b"ContextWindowExceededError" in response.body
    assert response.seconds < 5


# 7. HTTPS and headers


def test_http_redirects(stack: Stack) -> None:
    assert request(f"http://localhost:{stack.env['HTTP_PORT']}/").status == 308


def test_security_headers(stack: Stack) -> None:
    headers = {name.lower(): value for name, value in request(f"{stack.public}/").headers.items()}
    assert "strict-transport-security" in headers
    assert "content-security-policy" in headers
    assert headers["x-frame-options"] == "DENY"
    assert "server" not in headers


def test_large_request_refused(stack: Stack) -> None:
    # Send only the headers: Caddy refuses on Content-Length and closes the
    # connection, which would break a client still sending the body.
    conn = http.client.HTTPSConnection("localhost", int(stack.env["HTTPS_PORT"]), context=INSECURE, timeout=30)
    conn.putrequest("POST", "/v1/chat/completions")
    conn.putheader("Authorization", f"Bearer {stack.new_key()}")
    conn.putheader("Content-Length", "2000000")
    conn.endheaders()
    assert conn.getresponse().status == 413


# 8. Network isolation


def test_db_has_no_internet(stack: Stack) -> None:
    result = stack.compose("exec", "-T", "db", "wget", "-q", "-T", "5", "-O", "/dev/null", "https://example.com")
    assert result.returncode != 0


def test_ollama_not_published(stack: Stack) -> None:
    assert stack.compose("port", "ollama", "11434").stdout.strip() in ("", ":0")


def test_admin_port_local_only(stack: Stack) -> None:
    assert stack.compose("port", "litellm", "4000").stdout.strip() == f"127.0.0.1:{stack.env['ADMIN_PORT']}"


# 9. No secrets or prompts in logs


def test_no_secrets_in_logs(stack: Stack) -> None:
    marker = "zebra-test-42"
    assert stack.chat(stack.new_key(), f"Repeat: {marker}", max_tokens=5).status == 200
    caddy = stack.compose("logs", "caddy").stdout
    litellm = stack.compose("logs", "litellm").stdout
    for key in [stack.master, *stack.keys]:
        assert key not in caddy
        assert key not in litellm
    assert marker not in litellm


# 11. Restart


def test_data_survives_restart(stack: Stack) -> None:
    key = stack.new_key()
    for action in ("down", "up"):
        subprocess.run([sys.executable, "infra/setup_local.py", action], cwd=ROOT, check=True, capture_output=True)
    assert request(f"{stack.public}/v1/models", key=key).status == 200
