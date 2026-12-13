# AGENTS.md

The README says what this project is. This file says how to change it. The first four rules adapt Andrej Karpathy's notes on common LLM coding mistakes, as collected in [andrej-karpathy-skills](https://github.com/multica-ai/andrej-karpathy-skills).

## How to work

1. Think before you change anything. State your assumptions. If a request can be read two ways, name both and ask. If a simpler approach exists, say so before you start.
2. Write the least code that solves the problem. Add no speculative features, options or abstractions. This project's own code is configuration, a setup script and checks. A new service or dependency needs someone who asked for it.
3. Change only what the task needs, in the style of the code around it. Each changed line should trace back to the request. Report unrelated problems instead of fixing them in the same change.
4. Decide how you will prove the change works before you make it, then run that check. A change to the stack is not done until the stack has run with it.

## Checks

Run these before you hand back a change:

```sh
uvx ruff check . && uvx ruff format --check .
```

After a change to `compose.yaml`, `config.yaml` or `Caddyfile`, also run the stack and measure it, then stop it:

```sh
python3 infra/setup_local.py up
python3 benchmarks/usecases.py
python3 infra/setup_local.py down
```

Then run the sections of [infra/TESTING.md](infra/TESTING.md) that cover what you changed.

## Rules that are easy to break

- Three settings must agree. `OLLAMA_CONTEXT_LENGTH` in `compose.yaml` equals `max_input_tokens` in `config.yaml`. The default `tpm_limit` is at least `max_input_tokens` plus the default `max_tokens`. If it is lower, long prompts always get 429.
- The LiteLLM admin port binds to `127.0.0.1` only. Ollama and Postgres publish no ports.
- Caddy forwards only the routes in its `@inference` matcher. Opening a route is a security decision: add it to section 5 of the test plan.
- Pin every image to an exact version.
- Never commit `.env` or `.env.local`. Never write a key, prompt or reply to a log.
- Key limits appear in `config.yaml`, `infra/README.md` and `infra/TESTING.md`. Change all three together.
