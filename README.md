# Self-hosted LLM gateway

Run language models on your own servers and give each team or app its own API key. Every key has limits, an expiry date and a usage record. Clients use the OpenAI API format, so existing code and libraries work unchanged.

The same setup runs on a laptop for development and on a Linux server for production. It combines Caddy for HTTPS, LiteLLM for keys and routing, Ollama to run the model, and Postgres for keys and usage.

## Try it on your laptop

You need Podman or Docker with Compose, Python 3.9 or later, and about 15 GB of free disk.

```sh
python3 infra/setup_local.py up
```

The first run downloads about 8 GB. When it finishes, it prints the chat page address, the admin UI address and your first API key.

## Documentation

| Read this | To |
|---|---|
| [infra/README.md](infra/README.md) | Set it up locally or on a server, manage keys, use the API, and look after it |
| [infra/TESTING.md](infra/TESTING.md) | Check that everything works before you deploy a change |
| [docs/DESIGN.md](docs/DESIGN.md) | Understand the problem it solves and why it is built this way |
| [docs/PLAN.md](docs/PLAN.md) | See what is planned next: CI, several models, vLLM and benchmarks |

## Status

Works today: one model on CPU through Ollama, per-key limits, TLS, a public allowlist of two routes, a local setup script and a test plan. GPU serving with vLLM, several models and published benchmarks are planned.
