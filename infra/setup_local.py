#!/usr/bin/env python3
"""Run the LLM inference stack on this machine for testing.

Usage:
    python3 infra/setup_local.py up      # check requirements, create .env.local, start
    python3 infra/setup_local.py key     # create another API key
    python3 infra/setup_local.py down    # stop, keep data
    python3 infra/setup_local.py reset   # stop and delete all local data

Uses Podman if it works, else Docker. Set CONTAINER_ENGINE=docker to choose Docker.
Uses only the Python standard library.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env.local"
PROJECT = "llm-local"

MIN_CPUS = 2
MIN_MEMORY_GB = 4
MIN_DISK_GB = 15

# Generous limits: the first run downloads about 8 GB.
UP_TIMEOUT_MIN = 30
MODEL_TIMEOUT_MIN = 30

# Settings added to .env.local, including to files from before they existed.
PROFILE_SETTINGS = {"COMPOSE_PROFILES": "cpu", "MODEL_PROFILE": "cpu"}

# Default host ports; the next free port is used if one is taken.
DEFAULT_PORTS = {"HTTP_PORT": 8080, "HTTPS_PORT": 8443, "ADMIN_PORT": 4000}


def fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def logs_hint(cmd: list[str]) -> str:
    return f"See what failed with: {' '.join(cmd)} -p {PROJECT} --env-file .env.local ps -a, then logs <service>"


def info(message: str) -> None:
    print(f"==> {message}", flush=True)


def find_compose() -> list[str]:
    """Return the compose command: CONTAINER_ENGINE if set, else Podman first, then Docker."""
    engines = [os.environ["CONTAINER_ENGINE"]] if os.environ.get("CONTAINER_ENGINE") else ["podman", "docker"]
    for cmd in ([engine, "compose"] for engine in engines):
        if shutil.which(cmd[0]) is None:
            continue
        result = subprocess.run([*cmd, "version"], check=False, capture_output=True, text=True)
        if result.returncode == 0:
            return cmd
    fail("Neither 'podman compose' nor 'docker compose' works. Install Podman or Docker with Compose v2.")
    return []  # unreachable


def engine_resources(engine: str) -> tuple[int, float]:
    """Return the CPUs and memory (GB) the container engine can use."""
    if engine == "podman":
        result = subprocess.run(["podman", "info", "--format", "json"], check=False, capture_output=True, text=True)
        if result.returncode != 0:
            fail("Podman is not running. On macOS or Windows, start it with: podman machine start")
        host = json.loads(result.stdout)["host"]
        return int(host["cpus"]), host["memTotal"] / 1024**3
    result = subprocess.run(["docker", "info", "--format", "{{json .}}"], check=False, capture_output=True, text=True)
    if result.returncode != 0:
        fail("Docker is not running. Start Docker and try again.")
    data = json.loads(result.stdout)
    return int(data["NCPU"]), data["MemTotal"] / 1024**3


def check_requirements(engine: str) -> None:
    cpus, memory_gb = engine_resources(engine)
    free_disk_gb = shutil.disk_usage(ROOT).free / 1024**3
    info(f"Container engine has {cpus} CPUs and {memory_gb:.1f} GB memory; {free_disk_gb:.0f} GB disk free")
    if cpus < MIN_CPUS:
        fail(f"Need at least {MIN_CPUS} CPUs for the container engine, found {cpus}.")
    if memory_gb < MIN_MEMORY_GB - 0.5:  # VMs report slightly less than their size
        fail(f"Need at least {MIN_MEMORY_GB} GB memory for the container engine, found {memory_gb:.1f} GB.")
    if free_disk_gb < MIN_DISK_GB:
        fail(f"Need at least {MIN_DISK_GB} GB free disk for images and the model, found {free_disk_gb:.0f} GB.")


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        return sock.connect_ex(("127.0.0.1", port)) != 0


def read_env() -> dict[str, str]:
    env = {}
    for line in ENV_FILE.read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            env[name.strip()] = value.strip()
    return env


def create_env_file() -> None:
    """Write .env.local with random secrets and free ports. Never overwrites."""
    ports = {}
    taken = set()
    for name, port in DEFAULT_PORTS.items():
        while not port_free(port) or port in taken:
            port += 1
        ports[name] = port
        taken.add(port)

    lines = [
        "# Local testing only. Created by infra/setup_local.py. Do not use in production.",
        "DOMAIN=localhost",
        *(f"{name}={value}" for name, value in PROFILE_SETTINGS.items()),
        "ACME_EMAIL=admin@example.com",
        f"POSTGRES_PASSWORD={secrets.token_hex(24)}",
        f"LITELLM_MASTER_KEY=sk-{secrets.token_hex(24)}",
        f"LITELLM_SALT_KEY=sk-{secrets.token_hex(24)}",
        "UI_USERNAME=admin",
        f"UI_PASSWORD={secrets.token_hex(16)}",
        *(f"{name}={port}" for name, port in ports.items()),
    ]
    fd = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write("\n".join(lines) + "\n")
    info(f"Created {ENV_FILE.name} with new secrets")


def add_missing_settings() -> None:
    missing = [name for name in PROFILE_SETTINGS if name not in read_env()]
    if missing:
        with ENV_FILE.open("a") as handle:
            handle.write("".join(f"{name}={PROFILE_SETTINGS[name]}\n" for name in missing))
        info(f"Added {', '.join(missing)} to {ENV_FILE.name}")


def check_ports(env: dict[str, str]) -> None:
    for name in DEFAULT_PORTS:
        port = int(env[name])
        if not port_free(port):
            fail(f"Port {port} ({name}) is in use. Stop what uses it, or change {name} in {ENV_FILE.name}.")


def compose(
    cmd: list[str], *args: str, capture: bool = False, timeout: int | None = None
) -> subprocess.CompletedProcess:
    full = [*cmd, "-p", PROJECT, "--env-file", str(ENV_FILE), *args]
    try:
        result = subprocess.run(full, cwd=ROOT, check=False, capture_output=capture, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        fail(f"'{' '.join(args)}' took over {timeout // 60} minutes. {logs_hint(cmd)}")
    if result.returncode != 0:
        if capture:
            print(result.stderr, file=sys.stderr)
        fail(f"'{' '.join(args)}' failed. See the output above.")
    return result


def pull_litellm_for_apple_silicon(cmd: list[str]) -> None:
    """LiteLLM's ARM images crash with 'illegal instruction' on Apple Silicon VMs.

    The x86 image runs under emulation instead.
    """
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        return
    config = json.loads(compose(cmd, "config", "--format", "json", capture=True).stdout)
    image = config["services"]["litellm"]["image"]
    info(f"Apple Silicon: pulling the x86 build of {image}")
    result = subprocess.run([cmd[0], "pull", "--platform", "linux/amd64", image], check=False)
    if result.returncode != 0:
        fail(f"Could not pull {image}.")


def wait_for_model(cmd: list[str]) -> None:
    """Block until the one-shot model download job has finished."""
    info("Waiting for the model downloads (about 1.7 GB on first run)")
    container = compose(cmd, "ps", "-a", "-q", "ollama-pull", capture=True).stdout.strip()
    if not container:
        fail("The ollama-pull container was not created.")
    deadline = time.monotonic() + MODEL_TIMEOUT_MIN * 60
    while time.monotonic() < deadline:
        state = subprocess.run(
            [cmd[0], "inspect", "--format", "{{.State.Status}} {{.State.ExitCode}}", container],
            check=False,
            capture_output=True,
            text=True,
        ).stdout.split()
        if state and state[0] == "exited":
            if state[1] != "0":
                fail(f"The model download failed. {logs_hint(cmd)}")
            return
        time.sleep(5)
    fail(f"The model download took over {MODEL_TIMEOUT_MIN} minutes. {logs_hint(cmd)}")


def create_key(env: dict[str, str], alias: str) -> str:
    url = f"http://127.0.0.1:{env['ADMIN_PORT']}/key/generate"
    body = json.dumps({"key_alias": alias}).encode()
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Authorization": f"Bearer {env['LITELLM_MASTER_KEY']}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)["key"]
    except urllib.error.HTTPError as error:
        fail(f"Key creation failed ({error.code}): {error.read().decode()[:300]}")
    except urllib.error.URLError as error:
        fail(f"Cannot reach LiteLLM on port {env['ADMIN_PORT']}: {error.reason}. Is the stack running?")
    return ""  # unreachable


def show_key(key: str, env: dict[str, str]) -> None:
    print(f"""
API key (shown once, store it safely):
  {key}

Test it:
  curl -k https://localhost:{env["HTTPS_PORT"]}/v1/chat/completions \\
    -H "Authorization: Bearer {key}" -H "Content-Type: application/json" \\
    -d '{{"model": "chat", "messages": [{{"role": "user", "content": "Hello"}}]}}'
""")


def cmd_up() -> None:
    cmd = find_compose()
    check_requirements(cmd[0])
    first_run = not ENV_FILE.exists()
    if first_run:
        create_env_file()
    add_missing_settings()
    env = read_env()
    check_ports(env)
    pull_litellm_for_apple_silicon(cmd)

    info("Starting the stack (first run downloads about 7 GB of images)")
    compose(cmd, "up", "-d", timeout=UP_TIMEOUT_MIN * 60)
    wait_for_model(cmd)

    print(f"""
The stack is running.

  Chat page:  https://localhost:{env["HTTPS_PORT"]}
              The certificate is self-signed: accept the browser warning.
  Admin UI:   http://localhost:{env["ADMIN_PORT"]}/ui
              Log in as {env["UI_USERNAME"]}, password UI_PASSWORD in {ENV_FILE.name}
""")
    if first_run:
        show_key(create_key(env, f"local-{int(time.time())}-{secrets.token_hex(3)}"), env)
    else:
        print("Create an API key with: python3 infra/setup_local.py key")


def cmd_key() -> None:
    if not ENV_FILE.exists():
        fail("No local setup found. Run: python3 infra/setup_local.py up")
    env = read_env()
    show_key(create_key(env, f"local-{int(time.time())}-{secrets.token_hex(3)}"), env)


def cmd_down(delete_data: bool) -> None:
    if not ENV_FILE.exists():
        fail("No local setup found.")
    cmd = find_compose()
    if delete_data:
        compose(cmd, "down", "-v")
        ENV_FILE.unlink()
        info(f"Stopped. Deleted all local data and {ENV_FILE.name}")
    else:
        compose(cmd, "down")
        info("Stopped. Data is kept; start again with: python3 infra/setup_local.py up")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the LLM inference stack locally.")
    parser.add_argument("action", choices=["up", "key", "down", "reset"], help="what to do")
    action = parser.parse_args().action
    if action == "up":
        cmd_up()
    elif action == "key":
        cmd_key()
    else:
        cmd_down(delete_data=action == "reset")


if __name__ == "__main__":
    main()
