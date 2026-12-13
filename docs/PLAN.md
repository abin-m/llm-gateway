# Plan

This plan builds what [DESIGN.md](DESIGN.md) describes. Each step ends with something that runs and a check that proves it. Estimates are for one person working with an AI coding assistant, counted in focused sessions of about 3 hours.

Work that needs no cloud machine comes first. Paid machines only confirm work that already runs on a laptop, and production and benchmarks come last, so they use the finished setup.

## Where things stand

Done and tested in CI:

- Compose stack: Caddy, LiteLLM, Ollama, Postgres, with security hardening
- Per-key limits, a limit ceiling, TLS and a public allowlist of three routes
- Model names `chat`, `chat-small` and `embed`, served by the `cpu` profile
- `infra/setup_local.py`, `infra/README.md` and `infra/TESTING.md`
- CI: static checks, an image scan, and pytest tests against the running stack
- `docs/DESIGN.md`, a top-level `README.md`, an MIT licence

Not done: GPU runtime, benchmarks, server deploy and operations.

## Decisions

| Decision | Choice |
|---|---|
| Cloud provider | AWS, paid plan, using the new-account credits |
| GPU machine | g6.xlarge (one L4, 24 GB) in us-east-1, on demand |
| Server | m7i-flex.large (2 CPUs, 8 GB), in the region nearest the users |
| Domain | A subdomain of the owner's domain, delegated to a Route 53 zone so Terraform can set its record |

## Order

| Step | Work | Where | Sessions | Cost |
|---|---|---|---|---|
| 1 | Phase 3: vLLM setup | Laptop | 2 | $0 |
| 2 | Phase 4: benchmark tools and laptop results | Laptop | 2 | $0 |
| 3 | Phase 5: deploy code, proved by one short launch | Laptop, 1 hour on AWS | 1.5 | about $0.10 |
| 4 | Phase 6: backups, restore drill and monitoring | Laptop | 1.5 | $0 |
| 5 | GPU session A: phase 3 on a GPU | g6.xlarge, about 4 hours | 1 | about $3.50 |
| 6 | GPU session B: GPU benchmarks | g6.xlarge, about 5 hours | 1 | about $4.50 |
| 7 | CPU server benchmarks, then go live | m7i-flex.large | 1 | about $1, then monthly |

Total: about 10 sessions and $10 to $15 of AWS usage before production.

## Phase 3: vLLM and fallbacks

| Task | Files | Where | Done when |
|---|---|---|---|
| Add a `vllm` service with `profiles: [gpu]`, a pinned `vllm/vllm-openai` image, GPU access, a Hugging Face cache volume and the same hardening as the other services | `compose.yaml` | Laptop | `compose config` passes for each profile |
| Write the GPU model file, using the same names with `hosted_vllm/` models | `config/models.gpu.yaml` | Laptop | `/v1/models` lists the same names as the CPU profile |
| One vLLM service per model, each with a share of GPU memory set by `--gpu-memory-utilization` | `compose.yaml` | GPU | Both models load on one 24 GB GPU |
| Fallback from `chat` on vLLM to `chat-fallback` on Ollama, in the `gpu` profile | `config/models.gpu.yaml`, `config.yaml` | Laptop | Stopping vLLM sends requests to Ollama, and clients see only slower replies |
| Rehearse the `gpu` profile with vLLM's x86 CPU build and a 0.5B model | `compose.yaml` | Step 3's launch | The tests pass against vLLM on CPU |
| Write the model switch procedure as a runbook, and test it | `infra/README.md` | Laptop, then GPU | A model behind `chat` is replaced with no failed requests during a test load |
| Run the test suite on the GPU host | | GPU | All tests pass with `COMPOSE_PROFILES=gpu` |

vLLM's Arm CPU build exits after loading weights under Podman on Apple Silicon, with no error. So the rehearsal runs on the x86 machine that step 3 launches.

The fallback works on the laptop: with the gpu model file and no vLLM, `chat` and `chat-small` answer from Ollama and the tests pass.

Check in GPU session A:

- A prompt over 8,192 tokens on `chat` gets 400 from vLLM. LiteLLM's length check doesn't apply to the vLLM deployment.
- Both vLLM services start, with 0.80 and 0.12 of GPU memory, under the 4,096 process limit.
- `test_overload_refused` passes. With vLLM, it sends 21 requests at once.

Keep vLLM sleep mode out of this phase. It needs development-mode endpoints and stays an experiment.

## Phase 4: Benchmarks

| Task | Files | Where | Done when |
|---|---|---|---|
| A benchmark script that runs GuideLLM in a container on the backend network, so it can reach a runtime directly and through the gateway | `benchmarks/run.py` | Laptop | One command runs every scenario on one machine |
| Scenarios: one user, fixed concurrency, a concurrency sweep, overload, and a model switch | `benchmarks/scenarios.yaml` | Laptop | All scenarios run on the laptop |
| Record hardware, image versions, model, quantisation and settings with each result | `benchmarks/run.py` | Laptop | Every result file is self-describing |
| Result format and storage | `benchmarks/results/<date>-<hardware>.json` | Laptop | The format is documented |
| Chart generator for the README: latency against concurrency, and gateway overhead | `benchmarks/chart.py` | Laptop | The README shows the chart |
| A quality check comparing the CPU and GPU versions of `chat` on a small fixed question set | `benchmarks/quality.py` | Laptop, then GPU | The gap is reported as a number |
| Run on three tiers: laptop, small CPU server, one GPU | `benchmarks/results/` | All three | Three result files are committed |
| Write the method and how others can submit their results | `benchmarks/README.md` | Laptop | Someone else can run it without help |

Check: a second person reproduces one result within 10%.

## Phase 5: Server deploy

| Task | Files | Where | Done when |
|---|---|---|---|
| Terraform for one VM, its firewall (22 from one address, 80 and 443 from anywhere) and a DNS record. The instance type and profile are variables, so the same code creates the GPU machine. | `infra/terraform/` | Laptop | `terraform apply` creates the server |
| cloud-init: install Podman, set the low-port setting, enable lingering and the restart service, clone the repository and start the stack | `infra/terraform/cloud-init.yaml` | Laptop | A new server serves HTTPS with no manual steps, apart from writing `.env` |
| A shutdown timer on GPU machines, with shutdown set to terminate | `infra/terraform/` | Laptop | A GPU machine deletes itself after 5 hours |
| Smoke tests against the live domain after each deploy, using a subset of the pytest suite | `tests/`, `.github/workflows/deploy.yml` | Laptop | A deploy fails visibly if the routes or TLS are wrong |
| Go live on the production domain | | Server | The smoke tests pass against the domain |
| Teardown | | | `terraform destroy` removes everything |

Secrets are never stored in Terraform state or in Git. The operator writes `.env` on the server once. The domain, the admin's IP address and other deployment details go in an untracked `terraform.tfvars`, never in the repository.

## Phase 6: Operations

| Task | Files | Where | Done when |
|---|---|---|---|
| A daily `pg_dump` from a systemd user timer, keeping 14 days | `infra/backup/` | Laptop, then server | A backup file appears each day |
| A restore drill script that restores into a fresh stack and checks an old key still works | `infra/backup/restore_drill.py` | Laptop | The drill passes |
| An opt-in `monitoring` profile: Prometheus scraping LiteLLM and vLLM, and Grafana with one dashboard | `compose.yaml`, `infra/monitoring/` | Laptop | The dashboard shows latency, 429s and tokens per second |
| One alert: the latency target is missed for 10 minutes | `infra/monitoring/` | Laptop | A test overload triggers it |
| A key-request CLI for team leads, if the admin UI proves too slow for them | `infra/keys.py` | | Only build if someone asks |
| Track maintenance time monthly for the design's cost figures | `docs/maintenance-log.md` | | Three months of entries |

## Billing

Before the first launch:

- Request a quota of 4 vCPUs for "Running On-Demand G and VT instances" in us-east-1. Approval can take days.
- Create an AWS Budgets alert at $10, $25 and $50, and turn on Cost Anomaly Detection.
- After moving to the paid plan, check in Billing that the remaining credits carried over.

On every paid session:

- Run `terraform destroy` at the end. A stopped machine still bills for its disk.
- Download images and models on each launch. Downloads into AWS are free, and a stored disk snapshot costs more between sessions.
- Use on-demand machines for benchmarks. Spot machines can be reclaimed mid-run, which spoils the timings.
- Use the default VPC. Add no NAT gateway or load balancer, and keep an Elastic IP only on the production server.

An always-on server costs about $75 a month, or about $50 with a 1-year Savings Plan. Keep it running only while someone uses it.

## Out of scope for this plan

Kubernetes and a Helm chart, two-server high availability, vLLM sleep mode, and a chat product. [DESIGN.md](DESIGN.md) lists when to revisit each.
