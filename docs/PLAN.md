# Plan

This plan builds what [DESIGN.md](DESIGN.md) describes, in order. Each phase ends with something that runs and a check that proves it. Estimates are for one person working with an AI coding assistant, counted in focused sessions of about 3 hours.

## Where things stand

Done and tested locally:

- Compose stack: Caddy, LiteLLM, Ollama, Postgres, with security hardening
- Per-key limits, a limit ceiling, TLS and a public allowlist of three routes
- `infra/setup_local.py`, `infra/README.md` and `infra/TESTING.md`
- The public repository on GitHub
- CI: static checks, an image scan, and pytest tests against the running stack (phase 1)
- Model names `chat`, `chat-small` and `embed`, and the `cpu` profile (phase 2)
- `docs/DESIGN.md`, a top-level `README.md`, an MIT licence, `pyproject.toml` with ruff settings, and `.editorconfig`

Not done: GPU runtime, benchmarks and server deploy.

## Decisions needed before starting

| Decision | Needed for | Options |
|---|---|---|
| Where the repository lives, and whether it is public | Phase 0 | Public GitHub is best for a portfolio and community results |
| Access to a GPU machine | Phases 3 and 4 | Rent a cloud GPU by the hour, about 10 hours in total. vLLM work can't be tested without one. |
| Cloud provider and a domain name | Phase 5 | Any provider with a VM and a firewall. The domain must allow DNS changes. |

## Phase 0: Publish the repository

Estimate: half a session. The README, the secret check, the MIT licence and the first commits are done. Pushing remains.

| Task | Files | Done when |
|---|---|---|
| Add a top-level README that says what the project is and links to `infra/README.md`, `docs/DESIGN.md` and this plan | `README.md` | A newcomer knows where to start |
| Choose a licence. MIT or Apache 2.0 match the parts it builds on. | `LICENSE` | The licence file exists |
| Check that no secret is tracked | `.gitignore` | `git status` shows no `.env` or `.env.local` |
| First commit, then push | | The repository is online |

## Phase 1: CI

Estimate: 2 sessions.

The test plan becomes automated tests, so every change is checked the same way.

| Task | Files | Done when |
|---|---|---|
| Turn the command-line checks in `TESTING.md` into pytest tests that run against a running local stack. The browser checks stay manual. | `tests/test_stack.py`, `tests/conftest.py`, `pyproject.toml` | `pytest` passes against `setup_local.py up` |
| Static checks: `compose config`, `caddy validate`, `ruff` for Python, and `yamllint` | `.github/workflows/ci.yml` | A broken `Caddyfile` fails CI |
| Integration job: start the stack with `setup_local.py up`, run pytest, run `reset` | `.github/workflows/ci.yml` | The job passes on a pull request |
| Scan the pinned images with Trivy, and fail on critical vulnerabilities that have a fix | `.github/workflows/ci.yml` | The scan report appears in CI |
| Renovate opens pull requests when a pinned image has a new version | `renovate.json` | A test update pull request runs the full CI |
| Shrink `TESTING.md` to the manual browser checks, and link to the tests for the rest | `infra/TESTING.md` | Each check is written in one place only |

Risk: GitHub's hosted runners have no GPU and limited memory. The integration job uses the CPU profile and the 1.5B model, which fit.

## Phase 2: Logical model names and profiles

Estimate: 2 sessions. No GPU needed.

| Task | Files | Done when |
|---|---|---|
| Move the model list out of `config.yaml` into `config/models.cpu.yaml`, and load it with LiteLLM's `include:` directive | `config.yaml`, `config/models.cpu.yaml`, `compose.yaml` | The stack behaves as before |
| Mount the profile's model file at a fixed path, chosen by `MODEL_PROFILE` in `.env` | `compose.yaml`, `.env.example` | Changing `MODEL_PROFILE` changes the models served |
| Rename `qwen` to logical names: `chat`, `chat-small` and `embed`. Add the extra Ollama models to `ollama-pull`. | `config/models.cpu.yaml`, `compose.yaml` | `/v1/models` lists the three names |
| Add `profiles: [cpu]` to Ollama and `ollama-pull`. Set `required: false` on LiteLLM's `depends_on` for both runtimes. | `compose.yaml` | `COMPOSE_PROFILES=cpu` starts only the CPU runtime, without errors |
| Update the default and ceiling key limits to the new model names | `config.yaml` | A new key can use all three names |
| Tests: each name answers, a key limited to `chat-small` gets 401 or 403 on `chat`, and the embeddings route works | `tests/` | CI passes |
| Allow `/v1/embeddings` through Caddy | `Caddyfile` | The route test passes, and the other routes are still blocked |
| Document the model names and how to add a model | `infra/README.md` | A reader can add a model without help |

Check first: how `include:` resolves relative paths. Mount both files into `/app/` so the path is the same either way.

## Phase 3: vLLM and fallbacks

Estimate: 2 sessions, plus about 4 hours on a rented GPU.

| Task | Files | Done when |
|---|---|---|
| Add a `vllm` service with `profiles: [gpu]`, a pinned `vllm/vllm-openai` image, GPU access, a Hugging Face cache volume and the same hardening as the other services | `compose.yaml` | `COMPOSE_PROFILES=gpu` starts vLLM on a GPU host |
| Write the GPU model file, using the same logical names with `hosted_vllm/` models | `config/models.gpu.yaml` | `/v1/models` lists the same names as the CPU profile |
| One vLLM service per model, each with a share of GPU memory set by `--gpu-memory-utilization` | `compose.yaml` | Both models load on one 24 GB GPU |
| Fallback from `chat` on vLLM to `chat` on Ollama, for a mixed profile that runs both | `config/models.gpu.yaml`, `config.yaml` | Stopping vLLM sends requests to Ollama, and clients see only slower replies |
| Write the model switch procedure as a runbook, and test it | `infra/README.md` | A model behind `chat` is replaced with no failed requests during a test load |
| Run the test suite on the GPU host | | All tests pass with `COMPOSE_PROFILES=gpu` |

Keep vLLM sleep mode out of this phase. It needs development-mode endpoints and stays an experiment.

## Phase 4: Benchmarks

Estimate: 3 sessions, plus about 6 hours on a rented GPU.

| Task | Files | Done when |
|---|---|---|
| A benchmark script that runs GuideLLM in a container on the backend network, so it can reach a runtime directly and through the gateway | `benchmarks/run.py` | One command runs every scenario on one machine |
| Scenarios: one user, fixed concurrency, a concurrency sweep, overload, and a model switch | `benchmarks/scenarios.yaml` | All scenarios run on the laptop |
| Record hardware, image versions, model, quantisation and settings with each result | `benchmarks/run.py` | Every result file is self-describing |
| Result format and storage | `benchmarks/results/<date>-<hardware>.json` | The format is documented |
| Chart generator for the README: latency against concurrency, and gateway overhead | `benchmarks/chart.py` | The README shows the chart |
| A quality check comparing the CPU and GPU versions of `chat` on a small fixed question set | `benchmarks/quality.py` | The gap is reported as a number |
| Run on three tiers: laptop, small CPU server, one GPU | `benchmarks/results/` | Three result files are committed |
| Write the method and how others can submit their results | `benchmarks/README.md` | Someone else can run it without help |

Check: a second person reproduces one result within 10%.

## Phase 5: Server deploy

Estimate: 2 sessions.

| Task | Files | Done when |
|---|---|---|
| Terraform for one VM, its firewall (22 from one address, 80 and 443 from anywhere) and a DNS record | `infra/terraform/` | `terraform apply` creates the server |
| cloud-init: install Podman, set the low-port setting, enable lingering and the restart service, clone the repository and start the stack | `infra/terraform/cloud-init.yaml` | A new server serves HTTPS with no manual steps, apart from writing `.env` |
| Smoke tests against the live domain after each deploy, using a subset of the pytest suite | `tests/`, `.github/workflows/deploy.yml` | A deploy fails visibly if the routes or TLS are wrong |
| Teardown | | `terraform destroy` removes everything |

Secrets are never stored in Terraform state or in Git. The operator writes `.env` on the server once.

## Phase 6: Operations

Estimate: 2 sessions.

| Task | Files | Done when |
|---|---|---|
| A daily `pg_dump` from a systemd user timer, keeping 14 days | `infra/backup/` | A backup file appears each day |
| A restore drill script that restores into a fresh stack and checks an old key still works | `infra/backup/restore_drill.py` | The drill passes |
| An opt-in `monitoring` profile: Prometheus scraping LiteLLM and vLLM, and Grafana with one dashboard | `compose.yaml`, `infra/monitoring/` | The dashboard shows latency, 429s and tokens per second |
| One alert: the latency target is missed for 10 minutes | `infra/monitoring/` | A test overload triggers it |
| A key-request CLI for team leads, if the admin UI proves too slow for them | `infra/keys.py` | Only build if someone asks |
| Track maintenance time monthly for the design's cost figures | `docs/maintenance-log.md` | Three months of entries |

## Order and total

| Phase | Sessions | GPU hours | Depends on |
|---|---|---|---|
| 0. Publish | 0.5 | 0 | |
| 1. CI | 2 | 0 | 0 |
| 2. Model names and profiles | 2 | 0 | 1 |
| 3. vLLM and fallbacks | 2 | 4 | 2 |
| 4. Benchmarks | 3 | 6 | 3 |
| 5. Server deploy | 2 | 0 | 1 |
| 6. Operations | 2 | 0 | 5 |

Total: about 13 sessions and 10 GPU hours. Phase 5 can run in parallel with phases 2 to 4.

Phases 0 to 4 make the project complete enough to present: tested on each change, serving several models on CPU and GPU, with published benchmarks. Phases 5 and 6 make it ready for an organisation to run.

## Out of scope for this plan

Kubernetes and a Helm chart, two-server high availability, vLLM sleep mode, and a chat product. [DESIGN.md](DESIGN.md) lists when to revisit each.
