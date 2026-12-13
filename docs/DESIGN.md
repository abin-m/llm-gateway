# Design: self-hosted LLM gateway

Status: draft, 11 December 2026

## Summary

Organisations want to use language models, but many cannot send their data to a third-party API, and cannot predict what it will cost. So teams run models themselves. Each team sets up its own Ollama or vLLM server, with no authentication, no limits and no record of who uses it.

This project gives an organisation one self-hosted endpoint for all its models. Every team gets its own API key, limits and usage record. Clients use the OpenAI API format, so existing code works once it points at the new base URL. The same setup runs on a laptop for development and on a server for production. Today it runs models on CPU with Ollama. GPU serving with vLLM is written and waits for a test on a GPU.

The project combines existing open-source parts. Its own work is the configuration, the defaults, the tests, the documentation and the benchmarks.

## Problem

| Who | Problem today |
|---|---|
| A team that wants to use an LLM | They can't send customer or internal data to a hosted API, so they run a model on a spare machine. Anyone on the network can use it, and nothing is logged. |
| The platform or IT team | Five teams run five model servers, each set up differently. None has TLS, keys or limits, and each needs patching. |
| Security and compliance | Nobody can say which data reached which model, or who has access. |
| Finance | Hosted API bills grow with usage and are hard to forecast. GPU servers sit idle at night. |
| Developers | Model names are written into application code. Changing the model means changing every app. |

What is missing in each case is authentication, limits, usage records and one shared setup in front of the models. Large companies build this with a Kubernetes platform team. Small and mid-sized organisations usually have no such team.

## Goals

1. One endpoint, using the OpenAI API format, for every model the organisation runs.
2. A key for each team or app, with limits, an expiry date and a usage record.
3. The same setup for local development and production, with one command for each.
4. Several models at once, with clients choosing by a stable name. Operators can change the model behind a name without breaking clients.
5. A CPU runtime for small models and laptops, and a GPU runtime (vLLM) for production throughput.
6. Run and maintain it with a few hours of work a month on one to three servers, without Kubernetes.
7. Published, reproducible benchmarks that others can run on their own hardware.

## Non-goals

- Training or fine-tuning models.
- Splitting one model across several servers. llm-d and the vLLM production stack do this on Kubernetes.
- A full chat product with history, accounts and file uploads. Open WebUI does this and can use this gateway as its backend.
- Retrieval-augmented generation (RAG), agents or prompt management.
- Kubernetes as a requirement. A Helm chart can come later, and the design keeps that path open.

## Industry context

| Trend | What it means for this project |
|---|---|
| The OpenAI API format is the common interface. vLLM, Ollama, SGLang and most hosted providers accept it. | The gateway exposes only this format. Clients can move between self-hosted and hosted models without code changes. |
| Open-weight models such as Llama, Qwen, Mistral, DeepSeek and gpt-oss are good enough for many internal tasks. | Running models in-house is practical. Operating them safely is the hard part, and this project addresses it. |
| Small models for focused tasks, such as classification, extraction and summaries, run well on CPUs. | The CPU runtime can serve production traffic for small models. |
| Regulation and data residency: GDPR, and the EU AI Act's obligations, which phase in from 2025 to 2027. | Keeping inference in-house, with a log of who used which model, supports both. |
| AI gateways are now their own product category: LiteLLM, Kong AI Gateway, Envoy AI Gateway, Portkey. | This project uses LiteLLM as its gateway and adds the runtimes, defaults and tests around it. |
| Kubernetes-native distributed inference: llm-d (a CNCF project) and the Gateway API Inference Extension add cache-aware routing and split prefill from decode. | These target large GPU fleets. This project targets the many organisations below that scale, and keeps a path to them through the same API. |
| Model switching on one GPU: vLLM's sleep mode lets several models share a GPU and wake in seconds. | It is a later option for serving more models than fit in GPU memory at once. |

## Existing solutions and where this fits

| Option | Good at | Gap this project fills |
|---|---|---|
| A hosted API (OpenAI, Anthropic, others) | The best models, no operations | Data leaves the organisation, and cost grows with use. The gateway can route to these as an opt-in fallback. |
| Ollama alone | Easiest way to run a model | No authentication, no limits, no TLS, no usage record |
| vLLM alone | High throughput on GPUs | Same gaps as Ollama, and one model per server |
| LiteLLM alone | Keys, limits, routing across providers | No model runtime. Its admin and management routes share the public port, and it serves plain HTTP. |
| Open WebUI | A full chat product | A user interface, not an API platform for other teams' apps |
| llm-d, vLLM production stack, KServe | Large GPU fleets on Kubernetes | Need a Kubernetes cluster, GPUs and a team to run them |

This project combines LiteLLM, Ollama, vLLM, Caddy and Postgres, and adds what none of them provides alone:

- TLS, a public allowlist of three routes, separate networks, non-root containers, and key limits with a ceiling.
- One command for local setup, and documented steps for production.
- Tests for security and function, run in CI on every change.
- Benchmarks published with their method, so readers can compare numbers.

## Reliability compared with a do-it-yourself setup

The project runs LiteLLM, Ollama and vLLM, so it can be no more reliable than they are. It does avoid the failures common in hand-built setups:

| Failure in a typical setup | How this design prevents it |
|---|---|
| A model server is reachable without a key | The runtimes have no public port and sit on a network with no route out. Only the gateway reaches them. |
| One user's burst blocks everyone | Each key has limits on requests per minute, tokens per minute and requests at once. Excess requests get an immediate 429, not a 5-minute timeout. |
| Overload causes timeouts and lost work | Gateway-wide and runtime queue caps reject early with 429, so clients can retry with backoff. |
| An image update breaks the stack | Every image is pinned to an exact version. The test plan runs before an update is accepted. |
| The stack doesn't come back after a reboot | Containers use the `always` restart policy, which Podman's restart service needs. The test plan covers restarts. |
| A certificate expires | Caddy renews certificates automatically, starting 30 days before expiry. |
| Keys and usage are lost with the disk | A documented `pg_dump` backup. A restore drill is on the roadmap. |

Known limit: one server is a single point of failure. High availability needs two gateway servers behind a load balancer, sharing one Postgres. It is on the roadmap for later, because most target users prefer a short outage to twice the server cost.

## What an organisation gains

| Role | Gain |
|---|---|
| Developers | One URL and one key format for every model. Any OpenAI client library works. |
| Team leads | A key per app or person, with its own limits. Usage is visible per key. |
| Platform or IT team | One stack to patch instead of one per team. Changes are config files under version control. |
| Security and compliance | Data stays on the organisation's servers. There is a record of which key called which model, and prompts are not stored. |
| Finance | A fixed server cost instead of per-token billing. The benchmark gives cost per million tokens on the organisation's own hardware. |

## Design principles

| Principle | Decision |
|---|---|
| Keep it simple | Five containers in one Compose file. No Kubernetes, message queue or service mesh. |
| Build only what's needed now | No chat history, RAG or plugin system. Each new part needs a user and a maintainer. |
| Reuse mature parts | LiteLLM for keys and routing, vLLM and Ollama for inference, Caddy for TLS. The project's own code is limited to configuration, a setup script and tests. |
| One job per component | Caddy handles the edge, LiteLLM handles identity and routing, the runtimes run models, and Postgres stores state. |
| Secure by default | Production settings are the defaults. Making things less safe needs an explicit change. |
| Least privilege | Containers drop all Linux privileges except those they need. The admin interface is on localhost only. Keys only reach the models they are given. |
| Fail fast and visibly | Limits return 429 straight away. Startup fails if a secret is missing. The setup script stops with a clear message. |
| Same setup for development and production | The same images, gateway, API and model names in both. Only the runtime and the hostname differ. |
| Configuration as code | Everything that defines behaviour is in Git: `compose.yaml`, `config.yaml`, `Caddyfile`. Secrets stay in `.env`. |
| Reproducible | Pinned image versions. Benchmarks record hardware, versions and settings. |
| Tested | Tests cover security and function. CI runs them on every change. |
| Stable client contract | Clients use logical model names. Operators change what is behind a name without client changes. |

## Architecture

```mermaid
flowchart LR
  apps[Apps and scripts] -->|HTTPS + API key| caddy
  page[Chat page] -->|HTTPS + API key| caddy
  admin[Admin, over SSH tunnel] --> litellm

  subgraph server[One server]
    caddy[Caddy<br/>TLS, route allowlist]
    litellm[LiteLLM<br/>keys, limits, routing]
    db[(Postgres<br/>keys, usage)]
    ollama[Ollama<br/>CPU profile]
    vllm[vLLM<br/>GPU profile]
  end

  caddy -->|/v1/chat/completions<br/>/v1/embeddings<br/>/v1/models| litellm
  litellm --> db
  litellm --> ollama
  litellm --> vllm
  litellm -.->|opt-in fallback| hosted[Hosted API]
```

| Component | Responsibility | Exists today |
|---|---|---|
| Caddy | TLS certificates, security headers, public route allowlist, the static chat page | Yes |
| LiteLLM | API key checks, per-key limits, usage records, routing model names to runtimes, fallbacks | Yes |
| Postgres | Hashed keys, teams, usage | Yes |
| Ollama | CPU inference, many small models, loading on demand | Yes, three models |
| vLLM | GPU inference with continuous batching, one model per service | Written, not yet run on a GPU |
| Chat page | Lets someone without code try a key | Yes, optional |

A request goes from the client over HTTPS to Caddy. Caddy passes only the three inference routes to LiteLLM. LiteLLM checks the key and its limits, picks a runtime for the requested model name, and streams the reply back.

## Runtimes: Ollama and vLLM

Status: Ollama runs today, in the `cpu` profile. The `gpu` profile runs vLLM and Ollama. It is written and waits for a test on a GPU.

| | Ollama | vLLM |
|---|---|---|
| Hardware | CPU, Apple Silicon, small GPUs | NVIDIA GPUs (and AMD with ROCm images) |
| Models per server | Many. Loads on demand and unloads idle ones. | One base model per server. LoRA adapters can share it. |
| Concurrency | Low. A few requests at once. | High. Continuous batching serves many requests together. |
| Model format | Quantised GGUF files, small and fast on CPU | Full-precision or quantised Hugging Face weights |
| Best for | Laptops, development, small models in production | Production throughput, larger models |

Both expose the OpenAI API, so LiteLLM treats them the same way.

The runtime is chosen with a Compose profile:

```sh
COMPOSE_PROFILES=cpu podman compose up -d   # Ollama
COMPOSE_PROFILES=gpu podman compose up -d   # vLLM
```

Each profile has its own LiteLLM model file, `config/models.cpu.yaml` or `config/models.gpu.yaml`, exposing the same logical model names. Everything else is shared.

## Serving several models

Status: `chat`, `chat-small` and `embed` run on the CPU profile and are written for the GPU profile. `code` is planned.

### Logical model names

Clients ask for a logical name, never for a runtime model:

| Logical name | Use | CPU profile | GPU profile |
|---|---|---|---|
| `chat` | General chat | Qwen 2.5 1.5B (Ollama) | Qwen 2.5 7B (vLLM) |
| `chat-small` | Fast, cheap tasks: classification, extraction | Qwen 2.5 0.5B (Ollama) | Same model on vLLM |
| `code` | Code help | A small code model (Ollama) | A 7B code model (vLLM) |
| `embed` | Embeddings for search | nomic-embed-text v1.5 (Ollama) | The same model on Ollama |

The names are the API contract. Operators choose which model sits behind each one, per environment. A key can be restricted to some names, for example `chat-small` only.

`embed` stays on Ollama in both profiles. Vectors from different embedding models can't be compared, so a search index built on one profile would break on the other. vLLM would also need `--trust-remote-code` for this model.

### How each runtime holds several models

- Ollama keeps up to `OLLAMA_MAX_LOADED_MODELS` models in memory and loads others on first use. The first request after a switch waits for the load, which takes seconds for small models.
- vLLM runs one service per model. Each service gets a share of GPU memory with `--gpu-memory-utilization`. A model that doesn't fit needs another GPU, or a CPU model behind the same name.
- vLLM sleep mode can keep more models than fit in memory and wake one in seconds. It needs development-mode endpoints and is CUDA-only, so it stays an experiment until those limits change.

### Switching models without breaking clients

To replace the model behind `chat`:

1. Add the new model as a second deployment under the name `chat`. LiteLLM spreads traffic across deployments with the same name.
2. Watch error rate and latency in the benchmark and the usage records.
3. Remove the old deployment and restart LiteLLM, which takes a few seconds.
4. If the new model misbehaves, put the old deployment back.

Clients see no change in URL, key or model name.

### Fallbacks

A model name can fall back to another when its runtime fails or is overloaded:

- `chat` on vLLM falls back to `chat-fallback`, the CPU model on Ollama. The service is slower but keeps running during GPU maintenance.
- The fallback has its own name. With two deployments under one name, LiteLLM answers a too-long prompt with a 429 instead of a 400, and clients retry it forever.
- LiteLLM uses a fallback only if the key may call it. Every model belongs to the access group `standard`, which new keys get.
- Opt-in only: falling back to a hosted API. This sends data outside the organisation, so it needs a written data policy and is off by default.

## Local and production parity

| | Local | Production |
|---|---|---|
| Command | `python3 infra/setup_local.py up` | `podman compose up -d` |
| Images | Same pinned versions | Same pinned versions |
| Gateway config, limits and API | Same | Same |
| Model names | Same | Same |
| Runtime | CPU profile by default | CPU or GPU profile |
| TLS | Self-signed, for `localhost` | Let's Encrypt, for the real domain |
| Secrets | `.env.local`, generated | `.env`, set by the operator |
| Tests | Full test plan | Smoke checks after each deploy |

Clients can notice one difference. Ollama runs quantised models, and vLLM usually runs full-precision ones, so the same model name can give slightly different answers in each environment. The benchmark includes a small quality check that measures the gap.

## Operations and maintenance cost

### Recurring work

These are estimates. Recording real time spent for three months is part of the benchmark plan.

| Task | How often | Estimated time | How it is reduced |
|---|---|---|---|
| Review and apply image updates | Monthly | 1 hour | Renovate opens update pull requests, and CI runs the test plan on each |
| Create or remove keys | On request | Minutes | Self-service in the admin UI. A CLI is planned. |
| Certificates | Never | 0 | Caddy renews them |
| Backups | Daily, automatic | 0 after setup | A scheduled `pg_dump` |
| Test a restore | Quarterly | 30 minutes | A scripted restore drill |
| Change or add a model | When needed | 30 minutes | Edit one model file, run the switch steps |
| Security fixes | When published | 1 hour | Pinned images make each update explicit and reviewable |

Expected total: two to four hours a month for one server.

### Infrastructure cost

Cost depends on hardware and is measured with the benchmark, not estimated:

```text
cost per 1M output tokens = server cost per hour / output tokens per hour at the latency target x 1,000,000
```

Each benchmark result gives "output tokens per hour at the latency target", so any organisation can enter its own server price. Comparing that number with hosted API prices shows where self-hosting pays off.

### Parts left out

Each part adds upgrades, security fixes and things to learn. These stay out until a user needs them: Kubernetes, a service mesh, Redis (needed only with several gateway instances), a separate metrics stack in the default install, and a custom user interface beyond the test page.

## Observability

The stack uses the monitoring its parts already have. Today that is:

- LiteLLM's usage records in Postgres, shown in its admin UI, for each key's requests and tokens.
- Caddy's JSON access logs, for status codes and latency at the edge.

A planned opt-in `monitoring` profile adds Prometheus and Grafana with one dashboard. It scrapes two endpoints:

- LiteLLM's `/metrics`, for request counts, latency, rate-limit hits and fallbacks per model and key. In v1.113.2 this code is under the MIT licence with no licence check.
- vLLM's `/metrics`, for queue length, cache use and token throughput.

Older LiteLLM releases limited Prometheus metrics to enterprise users, so some third-party pages still say so. Recheck this when upgrading LiteLLM, because its licence covers everything under `litellm/enterprise/` separately.

## Benchmarks and published results

The benchmarks answer the questions a potential adopter asks: how fast it is, how much the gateway costs in speed, how many users it serves, and what it costs per token.

### Metrics

| Metric | Why it matters |
|---|---|
| Time to first token, p50 and p95 | How responsive chat feels |
| Time between tokens, p50 and p95 | How smooth streaming feels |
| Output tokens per second, per request and in total | Throughput |
| Users served at once while meeting the latency target | Capacity in plain terms, such as "12 users with first token under 2 seconds" |
| Latency added by the gateway: direct to the runtime compared with through Caddy and LiteLLM | What the gateway costs in speed |
| Behaviour under overload: share of fast 429s compared with timeouts | Whether overload fails fast or hangs |
| Model switch time, cold and warm | What switching costs users |
| Memory used by the platform without the model | What the gateway itself costs |
| Cost per 1M output tokens | Comparison with hosted APIs |
| Time from clone to first working key | How easy it is to adopt |
| Quality gap between the CPU and GPU versions of a model | Whether local results match production |
| Maintenance hours per month | Real running cost |

### Method

- One tool for load: GuideLLM, from the vLLM project. It works with any OpenAI-compatible endpoint and runs single-user, fixed-concurrency and sweep tests.
- Every run records hardware, CPU or GPU model, memory, image versions, model and quantisation, and settings.
- Each scenario runs against the runtime directly and through the gateway, to measure the gateway's overhead.
- Fixed prompt sets with short, medium and long inputs. The random seed changes between runs, so the prefix cache doesn't inflate results.
- Results are saved as JSON in `benchmarks/results/<date>-<hardware>.json`, with a chart generated for the README.

### Hardware matrix

| Tier | Example |
|---|---|
| Laptop | Apple Silicon laptop, 4 cores given to containers |
| Small server | 2 CPUs, 8 GB memory |
| Medium server | 8 CPUs, 32 GB memory |
| One GPU | One 24 GB GPU |

### First data point

On an Apple Silicon laptop with 4 cores for containers, Qwen 2.5 1.5B on Ollama wrote about 49 tokens a second for one user through the gateway, with the first token in about 0.1 seconds (median of three runs). The gateway added about 22 ms to a short request compared with calling Ollama directly. The benchmarks replace these with repeated, recorded measurements.

### Sharing with the community

- Publish the method and the raw results with each chart, so anyone can check them.
- Accept results from other people's hardware as pull requests, using the same tool and file format. Together they form a table of figures for each hardware tier.
- State what the numbers do not show. They measure one gateway server, not a cluster.

## Security summary

`infra/README.md` and `infra/TESTING.md` give the full detail.

- Only `/v1/chat/completions`, `/v1/embeddings` and `/v1/models` are public. Everything else returns 404.
- TLS with HSTS. A strict Content Security Policy on the chat page.
- Postgres and the runtimes have no route to the internet. Ollama can reach the internet so that it can download models. Remove its `egress` network after the download to close that route.
- Containers drop all Linux privileges except those they need. LiteLLM runs as non-root, and Caddy has a read-only filesystem.
- Keys have default limits and a ceiling that even the admin can't exceed. Keys expire after 30 days by default.
- Prompts and replies are not written to logs or the database.

## Roadmap

[PLAN.md](PLAN.md) lists the phases, tasks and estimates. The repository, CI and logical model names are done. Next come vLLM with fallbacks, the benchmark tools, the server deploy code, and backups and monitoring, all built on a laptop. Short paid sessions on a GPU and a server then confirm them, run the benchmarks and go live. Kubernetes, two-server high availability and vLLM sleep mode come later, and only if users ask for them.

## Decisions

| Decision | Reason | Revisit when |
|---|---|---|
| Compose, not Kubernetes | Target users run one to three servers. Kubernetes would add the most maintenance of any choice. | Users need more than three servers or autoscaling |
| LiteLLM as the gateway | Widely used and OpenAI-compatible, with keys, limits, routing and fallbacks | It stops being maintained, or its licence changes |
| Caddy in front of LiteLLM | Automatic TLS and a route allowlist in about 50 lines of config | A load balancer handles TLS instead |
| Ollama for CPU, vLLM for GPU | Each is widely used on its hardware and serves the OpenAI API | Another runtime does better in the benchmark |
| Logical model names | Clients don't change when models change | Never: this is the API contract |
| Opt-in hosted fallback | Data must not leave the organisation without a decision | An organisation adopts a written data policy |

## Open questions

1. Should the GPU profile default to one larger model, or two smaller models sharing the GPU?
2. Is a key-request CLI enough self-service, or do teams need a small web form?
3. Which quality check is light enough for CI but still catches a real gap between CPU and GPU models?
