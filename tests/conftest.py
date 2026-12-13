"""Fixtures for tests against the local stack. Start it first with: python3 infra/setup_local.py up"""

from __future__ import annotations

import json
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "infra"))
import setup_local  # noqa: E402

MODEL = "chat"
MODELS = ["chat", "chat-small", "embed"]
# The gpu profile also serves these, used when vLLM fails.
FALLBACKS = ["chat-fallback", "chat-small-fallback"]

# The local stack uses Caddy's self-signed certificate for localhost.
INSECURE = ssl.create_default_context()
INSECURE.check_hostname = False
INSECURE.verify_mode = ssl.CERT_NONE


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=INSECURE))


@dataclass
class Response:
    status: int
    body: bytes
    headers: dict[str, str]
    seconds: float

    def json(self) -> dict:
        return json.loads(self.body)


def request(url: str, body: dict | bytes | None = None, key: str | None = None, timeout: int = 300) -> Response:
    """Send a GET, or a POST if there is a body. Returns error responses instead of raising."""
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    start = time.monotonic()
    try:
        with OPENER.open(req, timeout=timeout) as response:
            return Response(response.status, response.read(), dict(response.headers), time.monotonic() - start)
    except urllib.error.HTTPError as error:
        return Response(error.code, error.read(), dict(error.headers), time.monotonic() - start)


@dataclass
class Stack:
    # Kept out of repr, so a failing test never prints a key.
    env: dict[str, str] = field(repr=False)
    keys: list[str] = field(default_factory=list, repr=False)

    @property
    def public(self) -> str:
        return f"https://localhost:{self.env['HTTPS_PORT']}"

    @property
    def admin(self) -> str:
        return f"http://127.0.0.1:{self.env['ADMIN_PORT']}"

    @property
    def master(self) -> str:
        return self.env["LITELLM_MASTER_KEY"]

    def new_key(self, **limits: object) -> str:
        """Create a key with the default limits, so one test's limits don't affect the next."""
        response = request(f"{self.admin}/key/generate", {"key_alias": f"test-{time.time_ns()}", **limits}, self.master)
        assert response.status == 200, response.body[:300]
        key = response.json()["key"]
        self.keys.append(key)
        return key

    def chat(self, key: str, content: str, **params: object) -> Response:
        body = {"model": MODEL, "messages": [{"role": "user", "content": content}], **params}
        return request(f"{self.public}/v1/chat/completions", body, key)

    def parallel_limit(self, model: str) -> int:
        """The model's max_parallel_requests, or 0 if the profile has no such model."""
        models = request(f"{self.admin}/model/info", key=self.master).json()["data"]
        return next((m["litellm_params"]["max_parallel_requests"] for m in models if m["model_name"] == model), 0)

    def vllm_down(self) -> bool:
        """True when the gpu profile runs without vLLM, so every chat falls back to Ollama."""
        running = self.compose("ps", "--status", "running", "-q", "vllm-chat").stdout.strip()
        return self.env.get("MODEL_PROFILE") == "gpu" and not running

    def compose(self, *args: str) -> subprocess.CompletedProcess:
        cmd = [*setup_local.find_compose(), "-p", setup_local.PROJECT, "--env-file", str(setup_local.ENV_FILE), *args]
        return subprocess.run(cmd, cwd=ROOT, check=False, capture_output=True, text=True, timeout=600)


@pytest.fixture(scope="session")
def stack() -> Stack:
    if not setup_local.ENV_FILE.exists():
        pytest.exit("No local stack. Start it with: python3 infra/setup_local.py up", returncode=2)
    stack = Stack(setup_local.read_env())
    try:
        request(f"{stack.admin}/health/readiness", timeout=10)
    except OSError as error:
        pytest.exit(f"The local stack is not reachable ({error}). Start it with: python3 infra/setup_local.py up", 2)
    # Load the model, so the first timed test is not a cold start.
    assert stack.chat(stack.new_key(), "hi", max_tokens=1).status == 200
    return stack
