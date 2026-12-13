# Setup and operations

This guide covers running the stack on a laptop or a Linux server, managing API keys, calling the API and routine tasks. The [project README](../README.md) says what the project is for.

## Services

| Service | What it does | Reachable from |
|---|---|---|
| Caddy | HTTPS, security headers, serves the chat page, and forwards only `/v1/chat/completions`, `/v1/embeddings` and `/v1/models` | The internet, ports 80 and 443 |
| LiteLLM | Checks API keys, applies per-key limits, records usage, and hosts the admin UI | Caddy, and `127.0.0.1` on the server for admin |
| Ollama | Runs the models | LiteLLM only |
| Postgres | Stores hashed keys and usage | LiteLLM only |

The admin UI and key management are not reachable from the internet. You open them through an SSH tunnel, as described in [Manage API keys](#manage-api-keys).

The files you edit are in the repository root: `compose.yaml` (services), `config.yaml` (key limits), `config/models.cpu.yaml` (models) and `Caddyfile` (public routes and headers). The chat page is in `frontend/`.

## Requirements

| | Minimum | Recommended |
|---|---|---|
| CPU | 2 cores | 4 cores |
| Memory | 4 GB for containers | 8 GB |
| Free disk | 15 GB | 25 GB |
| CPU type | x86-64, or Apple Silicon for local testing | x86-64 for servers |

The container images take about 7 GB and the models about 1.7 GB.

Each model runs on CPU and serves one request at a time. With `chat` on 4 cores of an Apple Silicon laptop it writes about 50 tokens a second, and the first token arrives in under 0.2 seconds. It is slower on 2 cores.

Software:

- Podman 4 or later with `podman compose`, or Docker with Compose v2
- Python 3.9 or later, for the local setup script
- On a server: a domain name you control, and ports 80 and 443 open

On macOS or Windows, Podman and Docker run containers in a virtual machine. Give that machine at least the minimum CPU and memory above. With Podman: `podman machine set --cpus 4 --memory 8192`.

## Run it on your laptop

The setup script checks the requirements, creates a `.env.local` file with random secrets, starts everything, and creates your first API key.

```sh
python3 infra/setup_local.py up
```

The first run downloads about 8 GB. When it finishes, it prints:

- the chat page address, by default `https://localhost:8443`
- the admin UI address, by default `http://localhost:4000/ui`
- a new API key and a `curl` command to test it

If a default port is taken, the script picks the next free one and saves it in `.env.local`.

The chat page uses a self-signed certificate, so your browser shows a warning. Accept it to continue. Paste the API key into the page and select Connect.

Other commands:

```sh
python3 infra/setup_local.py key     # create another API key
python3 infra/setup_local.py down    # stop; keys and the model are kept
python3 infra/setup_local.py reset   # stop and delete all local data and .env.local
```

To check that everything works before you deploy a change, follow [TESTING.md](TESTING.md).

## Deploy to a server

These steps are for a Linux server with Podman. With Docker, use `docker compose` in place of `podman compose`.

1. Point your domain's DNS A record at the server. Caddy needs this to get a certificate from Let's Encrypt on first start.

2. Allow only ports 22, 80 and 443 in the server's firewall. Allow port 22 only from your own IP address.

3. Rootless Podman cannot use ports below 1024 by default. Allow ports 80 and 443:

   ```sh
   echo 'net.ipv4.ip_unprivileged_port_start=80' | sudo tee /etc/sysctl.d/90-unprivileged-ports.conf
   sudo sysctl --system
   ```

4. Copy the repository to the server. Create `.env` from the example and fill in every value:

   ```sh
   cp .env.example .env
   chmod 600 .env
   openssl rand -hex 32   # run once per secret
   ```

   `LITELLM_MASTER_KEY` and `LITELLM_SALT_KEY` must start with `sk-`. Never change `LITELLM_SALT_KEY` after the first start.

5. Start the stack:

   ```sh
   podman compose up -d
   ```

   The first start downloads the images and the model.

6. Check that the admin routes are blocked. Both commands should print 404:

   ```sh
   curl -s -o /dev/null -w '%{http_code}\n' https://your-domain/ui
   curl -s -o /dev/null -w '%{http_code}\n' https://your-domain/key/generate
   ```

7. Make the stack start again after a reboot:

   ```sh
   systemctl --user enable podman-restart.service
   loginctl enable-linger $USER
   ```

## Manage API keys

Open an SSH tunnel to the server, then open the admin UI in your browser:

```sh
ssh -L 4000:127.0.0.1:4000 your-server
```

Go to `http://localhost:4000/ui` and log in with `UI_USERNAME` and `UI_PASSWORD` from `.env`. Under Virtual Keys you can create, limit and delete keys, and see each key's usage.

A new key gets these limits unless you set others:

| Limit | Default | Highest allowed |
|---|---|---|
| Expiry | 30 days | 90 days |
| Requests per minute | 20 | 60 |
| Tokens per minute | 20,000 | 100,000 |
| Requests at once | 1 | 2 |

LiteLLM refuses to create a key above the highest values. Change both columns in `config.yaml`.

Give each person or app their own key. Never put the master key in the chat page or share it.

## Use the API

The API follows the OpenAI chat format, so any OpenAI client library works. Set the base URL to `https://your-domain/v1` and use your API key. Keep the key in an environment variable, not in code:

```sh
export LLM_API_KEY=sk-...   # your key
curl https://your-domain/v1/chat/completions \
  -H "Authorization: Bearer $LLM_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model": "chat", "messages": [{"role": "user", "content": "Hello"}]}'
```

Embeddings use `/v1/embeddings` with the model `embed`.

In Python:

```python
import os

from openai import OpenAI

client = OpenAI(base_url="https://your-domain/v1", api_key=os.environ["LLM_API_KEY"])
reply = client.chat.completions.create(model="chat", messages=[{"role": "user", "content": "Hello"}])
print(reply.choices[0].message.content)
```

## Models

Clients choose a model by name. The names stay the same when the model behind them changes.

| Name | Use | CPU profile (Ollama) | GPU profile |
|---|---|---|---|
| `chat` | General chat | Qwen 2.5, 1.5B | Qwen 2.5, 7B on vLLM |
| `chat-small` | Fast, simple tasks such as classification and extraction | Qwen 2.5, 0.5B | Qwen 2.5, 0.5B on vLLM |
| `embed` | Embeddings for search | nomic-embed-text v1.5 | The same model on Ollama, so embeddings match across profiles |

Two settings in `.env` choose what runs. Set both to the same value:

- `COMPOSE_PROFILES` chooses the runtimes. `cpu` runs Ollama. `gpu` runs vLLM and Ollama, and needs an NVIDIA GPU with `nvidia-container-toolkit` and a CDI spec.
- `MODEL_PROFILE` chooses the model list, `config/models.<MODEL_PROFILE>.yaml`.

On the GPU profile, `chat` and `chat-small` fall back to the CPU models on Ollama when vLLM fails, so clients get slower replies instead of errors. The fallbacks have their own names, `chat-fallback` and `chat-small-fallback`, and LiteLLM uses a fallback only if the key may call it.

A new key gets the model `standard`, an access group that every model in `config/models.*.yaml` belongs to. The key can call each model its profile serves, fallbacks included. To limit a key, list its model names in the admin UI instead, and include the matching fallback, for example `chat-small` and `chat-small-fallback`.

Ollama keeps one model in memory and loads another when a request asks for it. The first request after a switch waits a few seconds for the load. On a host with 8 GB or more, set `OLLAMA_MAX_LOADED_MODELS` to `3` in `compose.yaml` to keep all three loaded.

To add a model, or change the one behind a name:

1. Add or edit its entry in each `config/models.*.yaml`. Copy an existing entry, keep `access_groups: [standard]` so new keys can call it, keep `max_input_tokens` equal to `OLLAMA_CONTEXT_LENGTH` in `compose.yaml`, and set `mode: embedding` for an embedding model.
2. For an Ollama model, add an `ollama pull` line to the `ollama-pull` command in `compose.yaml`. For a vLLM model, add a service like `vllm-chat`, with its Hugging Face revision, `--max-model-len` equal to `max_input_tokens`, and a share of GPU memory that keeps the total under 0.95.
3. Run `podman compose up -d`, then `podman compose restart litellm`.

## Routine tasks

| Task | Command |
|---|---|
| See service status | `podman compose ps` |
| Read logs | `podman compose logs -f litellm` |
| Back up keys and usage | `podman compose exec db pg_dump -U litellm litellm > backup.sql` |
| Update an image | Change its version in `compose.yaml`, then `podman compose up -d` |

Ollama has internet access only so it can download models. After the download, you can remove the `egress` network from the `ollama` service in `compose.yaml`.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| LiteLLM keeps restarting on an Apple Silicon Mac | LiteLLM's ARM image crashes there with an illegal instruction | Use the setup script, which pulls the x86 image. Without the script, run `podman pull --platform linux/amd64 ghcr.io/berriai/litellm:v1.113.2` first. |
| The chat page shows "Rate limit or server busy" | The key passed its per-minute limit, or 2 requests are already running | Wait a minute, or raise the key's limits in the admin UI |
| A long prompt gets `429` with `Limit type: tokens`, and retrying never helps | The prompt plus `max_tokens` would pass the key's tokens-per-minute limit. Keys made before the limit was raised to 20,000 still have 4,000, which fits prompts of only about 3,000 tokens. | Raise the key's `tpm_limit` in the admin UI |
| A request fails after 5 minutes on Ollama, or 2 on vLLM | The reply took longer than the model's `timeout` in `config/models.*.yaml` | Set a lower `max_tokens`, send a shorter prompt, or add CPU cores |
| Caddy gets no certificate | DNS does not point at the server, or ports 80 and 443 are closed | Fix DNS or the firewall, then read the reason with `podman compose logs caddy` |
