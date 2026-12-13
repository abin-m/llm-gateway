# llm-gateway

Run language models on your own servers and give each team or app its own API key. Each key has rate limits, an expiry date and a usage record. The API uses the OpenAI format, so OpenAI client libraries work once you change the base URL.

The stack is Caddy for HTTPS, LiteLLM for keys and routing, Ollama for the model, and Postgres for keys and usage. It runs the same way on a laptop and on a Linux server.

## Try it locally

You need Podman or Docker with Compose, Python 3.9 or later, and 15 GB of free disk.

```sh
python3 infra/setup_local.py up
```

The first run downloads about 8 GB. The script then prints the chat page address, the admin UI address and an API key.

## Documentation

- [infra/README.md](infra/README.md): requirements, server deployment, key management, API use and troubleshooting
- [infra/TESTING.md](infra/TESTING.md): the automated tests and the manual checks to run before you deploy a change
- [docs/DESIGN.md](docs/DESIGN.md): the problem, the design and how it compares with other options
- [benchmarks/usecases.py](benchmarks/usecases.py): measures chat, document summaries, batch jobs, tool calls and several users at once against a running local stack
- [docs/PLAN.md](docs/PLAN.md): planned work: vLLM, benchmarks, the server deploy and operations, and what each costs on AWS

## Status

The stack serves three models on CPU through Ollama, under the names `chat`, `chat-small` and `embed`. A GPU profile with vLLM is written and waits for a test on a GPU. Per-key limits, TLS, the public route allowlist, the setup script and the tests work. CI runs the tests and an image scan on every pull request. Benchmarks and a server deploy are planned.
