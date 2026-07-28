# vLLM Ops Stack

A single-GPU, OpenAI-compatible LLM inference deployment with an auth-enforcing
reverse proxy, Prometheus/Grafana monitoring, and MLflow experiment tracking —
all launched from one `docker-compose.yml`.

## Services

| Service    | Image                             | Purpose                                                              | Published port |
|------------|------------------------------------|-----------------------------------------------------------------------|-----------------|
| vllm       | `vllm/vllm-openai:latest`          | OpenAI-compatible inference server, serves the configured HF model    | internal only   |
| nginx      | `nginx:1.27-alpine`                | Reverse proxy; the only public entrypoint, enforces per-user API-key auth (no rate limiting) | `8000` → `80`   |
| prometheus | `prom/prometheus:latest`           | Scrapes vLLM's `/metrics` every 5s                                     | `9090`          |
| grafana    | `grafana/grafana:latest`           | Auto-provisioned dashboard for latency/throughput/GPU cache metrics    | `3000`          |
| mlflow     | `ghcr.io/mlflow/mlflow:v2.14.1`    | Tracking server for prompts/responses/latency logged by the client    | `5000`          |

## Architecture

```
client ──► nginx :8000 ──► vllm :8000 (internal, not published)
                                 │
                                 ▼
                          prometheus :9090 ──► grafana :3000
mlflow :5000 (standalone tracking server, used directly by client/example.py)
```

All services share one Docker network (`vllm_net`). Only `nginx` needs to be
publicly reachable; Prometheus/Grafana/MLflow ports are published here for
convenience — feel free to remove those `ports:` entries if you don't want
them exposed on a public host.

## Prerequisites

- Docker Engine + the Compose plugin (`docker compose version`)
- An NVIDIA GPU with a recent driver
- [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
  installed and registered with Docker (`nvidia-ctk runtime configure --runtime=docker`,
  then restart the Docker daemon)

Verify GPU visibility before starting the stack:

```bash
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi
```

## Local / self-hosted run

```bash
cp .env.example .env
cp client/.env.example client/.env
cp nginx/api_keys.map.example nginx/api_keys.map
# edit .env: set HUGGING_FACE_HUB_TOKEN (if needed), GRAFANA_ADMIN_PASSWORD
python scripts/manage_api_keys.py add <your-username>
# copy the printed key into client/.env as NGINX_API_KEY
docker compose up -d
```

First boot can take several minutes while the model downloads and loads —
this is why the vLLM healthcheck has a 300s `start_period`. Watch progress with:

```bash
docker compose logs -f vllm
```

Once `vllm` reports healthy (`docker compose ps`):

- Inference (through nginx, auth required):
  `curl -H "Authorization: Bearer <your-api-key>" http://localhost:8000/v1/models`
- Health (no auth required): `curl http://localhost:8000/health`
- Grafana: http://localhost:3000 (login from `.env`)
- Prometheus: http://localhost:9090
- MLflow: http://localhost:5000

## Managing API keys

Each user/client gets their own key via `scripts/manage_api_keys.py`, which
edits `nginx/api_keys.map` (gitignored — real secrets, never commit it):

```bash
python scripts/manage_api_keys.py add <username>      # provision a new key
python scripts/manage_api_keys.py list                # list users (keys masked)
python scripts/manage_api_keys.py list --show-full    # list users with full keys
python scripts/manage_api_keys.py revoke <username>    # remove a user's access
python scripts/manage_api_keys.py rotate <username>    # replace a user's key
```

nginx doesn't watch this file for changes — after any `add`/`revoke`/`rotate`,
reload nginx to apply it (pass `--reload` to any of the above to do this
automatically):

```bash
docker compose exec nginx nginx -s reload
```

This is a graceful, zero-downtime reload — it doesn't touch the `vllm`
container or drop in-flight requests. `docker compose logs nginx` shows
`user=<name>` on every request line so you can tell who did what. Note:
there is no per-user rate limiting — any valid key can send requests as
fast as it wants, so one user (or a runaway script) can fully monopolize
the GPU. Fine for a single trusted user/small group; add rate limiting
back (`limit_req_zone`/`limit_req` in `nginx/templates/default.conf.template`)
if you ever have untrusted or many concurrent users.

## Vast.ai deployment

1. **Rent an instance** with an image/template that already includes Docker +
   NVIDIA Container Toolkit (most Vast.ai "Docker" templates do), and a single
   GPU with enough VRAM for your chosen model.
2. In the instance's port-forwarding config, **open port 8000** (nginx). Also
   open 3000/5000/9090 if you want Grafana/MLflow/Prometheus reachable from
   outside — otherwise leave them internal-only.
3. **SSH into the instance** using the connection details Vast.ai gives you.
4. **Get the project onto the box**, e.g.:
   ```bash
   git clone <your-repo-url> vllm-ops-stack
   cd vllm-ops-stack
   ```
   (or `scp -r` the folder if you're not using git)
5. **Configure `.env`**:
   ```bash
   cp .env.example .env
   cp client/.env.example client/.env
   cp nginx/api_keys.map.example nginx/api_keys.map
   nano .env   # set HUGGING_FACE_HUB_TOKEN, GRAFANA_ADMIN_PASSWORD
   python scripts/manage_api_keys.py add <your-username>   # note the printed key
   ```
6. **Start the stack**:
   ```bash
   docker compose up -d
   docker compose logs -f vllm   # watch model download/load
   ```
7. **Point the client at the instance's public IP** (or Vast.ai's forwarded
   host:port) in `client/.env`:
   ```
   NGINX_BASE_URL=http://<public-ip>:8000/v1
   NGINX_API_KEY=<the key printed in step 5>
   MLFLOW_TRACKING_URI=http://<public-ip>:5000
   ```
   Then from your local machine: `cd client && pip install -r requirements.txt && python example.py`

## Swapping the model / tuning for VRAM

Edit `MODEL_NAME`, `MAX_MODEL_LEN`, and `GPU_MEMORY_UTILIZATION` in `.env`,
then `docker compose up -d` (recreates only the `vllm` container). Changing
`MODEL_NAME` triggers a fresh download into the `hf_cache` volume on next
start. Gated models (Llama, some Qwen checkpoints, etc.) require
`HUGGING_FACE_HUB_TOKEN`.

Rough starting points (actual usable context also depends on concurrent
requests and KV cache pressure — lower `MAX_MODEL_LEN` or
`GPU_MEMORY_UTILIZATION` if you hit OOM):

| VRAM   | Example model size | Suggested `MAX_MODEL_LEN` | Suggested `GPU_MEMORY_UTILIZATION` |
|--------|---------------------|-----------------------------|--------------------------------------|
| 2-4 GB | ~0.5B                | 1024                         | 0.85 (see note below)                |
| 12 GB  | ~3-4B                | 4096                         | 0.85                                 |
| 16 GB  | ~4-7B                | 8192                         | 0.90                                 |
| 24 GB  | ~7-13B               | 16384                        | 0.90                                 |
| 48 GB+ | ~13-34B              | 32768                        | 0.92                                 |

If you hit CUDA OOM: lower `GPU_MEMORY_UTILIZATION` first, then
`MAX_MODEL_LEN` if that's not enough.

### Very low VRAM (2-4 GB, e.g. a laptop RTX 3050)

There's no headroom to spare, so:
- Use the smallest instruct models, e.g. `Qwen/Qwen2.5-0.5B-Instruct` — a 4B
  model simply will not fit.
- `docker-compose.yml` already passes `--enforce-eager` to vLLM, which
  disables CUDA graph capture (that otherwise reserves extra VRAM upfront)
  at the cost of a bit of throughput.
- Keep `MAX_MODEL_LEN` small (1024-2048) and `GPU_MEMORY_UTILIZATION` around
  0.60-0.85 to cap KV cache size.
- vLLM's own CUDA context + PyTorch overhead can eat several hundred MB
  before the model even loads, so success at 2 GB is not guaranteed —
  if it still OOMs, this GPU may be too small for vLLM regardless of model.

## Running under Docker Desktop on Windows (WSL2)

This stack has been tested end-to-end on Windows via Docker Desktop's WSL2
backend (RTX 3050 laptop GPU, 2GB VRAM). A few WSL2-specific things to know:

- **`RuntimeError: UVA is not available` in the vLLM logs.** vLLM disables
  pinned memory (and therefore CUDA UVA) under WSL2 by default, because
  older WSL2 kernels had a buggy pinned-memory allocator. The newer vLLM V1
  GPU model runner hard-requires UVA, so it crashes immediately on
  `init_device()` unless pinned memory is explicitly re-enabled.
  `docker-compose.yml` already sets `VLLM_WSL2_ENABLE_PIN_MEMORY=1` on the
  `vllm` service to fix this — it's a no-op on native Linux hosts (e.g.
  Vast.ai). If you still hit this error, update your WSL2 kernel
  (`wsl --update` in PowerShell, then restart Docker Desktop) — the fix
  only applies on kernel 4.19.121+.
- **GPU passthrough** works via Docker Desktop's built-in WSL2 GPU support;
  you don't need a separate NVIDIA Container Toolkit install on Windows
  itself (unlike native Linux). Verify with
  `docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi`.
- **PowerShell's `curl` is aliased to `Invoke-WebRequest`**, which does not
  parse bash-style `curl -H ... -d '...'` flags/quoting. Use
  `Invoke-RestMethod` with a `-Headers` hashtable and `ConvertTo-Json` body
  instead, e.g.:
  ```powershell
  $headers = @{ Authorization = "Bearer <your-api-key>" }
  $body = @{ model = "<MODEL_NAME>"; messages = @(@{role="user"; content="hi"}) } | ConvertTo-Json
  Invoke-RestMethod -Uri "http://localhost:8000/v1/chat/completions" -Method POST -Headers $headers -Body $body -ContentType "application/json" -TimeoutSec 30
  ```

## Monitoring

- Grafana (`:3000`) auto-provisions the Prometheus datasource and a
  **vLLM Overview** dashboard (folder "vLLM") with panels for
  time-to-first-token (p50/p95), end-to-end latency (p50/p95), token
  throughput, requests running/waiting, totals over the last 15 minutes, and
  GPU KV cache usage %.
- Prometheus (`:9090`) is useful for ad hoc PromQL queries against the same
  metrics.

## MLflow / client

`client/example.py` uses LangChain's `ChatOpenAI` pointed at the nginx
endpoint, with `mlflow.langchain.autolog()` enabled and experiment
`"conversation"`, so every call's prompt, response, and latency gets logged
automatically.

```bash
cd client
pip install -r requirements.txt
cp .env.example .env   # edit if not using localhost
python example.py
```

For interactive testing (repeated prompts, watching Grafana/MLflow update
live, testing prefix-cache warmup) use `chat.py` instead — a REPL that keeps
conversation history and logs each turn as its own MLflow run:

```bash
python chat.py
```

Type a message, press Enter, get a response; type `exit` or `quit` to stop.
Each turn shows up in MLflow as `chat-turn-1`, `chat-turn-2`, etc.

View the logged runs at the MLflow UI (`:5000`).

## Security notes

- **Per-user API keys, not a single shared secret.** Each user/client gets
  their own randomly generated key (`scripts/manage_api_keys.py`), mapped to
  a username in nginx via `nginx/api_keys.map`. This means:
  - `docker compose logs nginx` shows *which* user made each request
    (`user=<name>` in the access log).
  - A single leaked/compromised key can be revoked
    (`manage_api_keys.py revoke <username>`) without rotating everyone
    else's key.
- **Still not "real" auth** — proportionate to a single-operator/small-team
  hobby deployment, not enterprise infra:
  - Keys are static, long-lived secrets with no built-in expiry or automatic
    rotation; revocation/rotation is a manual script run.
  - `nginx/api_keys.map` is plaintext on disk, not encrypted at rest — treat
    it like any other secret file (it's gitignored; keep host access
    controlled).
  - **No rate limiting** — any valid key can send requests as fast as it
    wants, so a single key (or a bug in a client) can fully monopolize the
    GPU. Deliberately removed for a single-user/trusted-group setup; add
    `limit_req_zone`/`limit_req` back in
    `nginx/templates/default.conf.template` if that stops being true.
  - No scopes/roles/quotas — every valid key can do everything any other
    key can.
  - Before using this for anything beyond personal/small-team use, replace
    this with real OAuth2/OIDC or an API gateway (Kong, Envoy + JWT, a cloud
    provider's gateway, etc.).
- Once you've confirmed nginx is correctly proxying and enforcing auth,
  **remove (or keep commented) the optional direct `vllm` port mapping** in
  `docker-compose.yml` — `vllm` should never be reachable except through
  nginx.
- This stack serves plain HTTP. If deploying somewhere with real user
  traffic, put TLS termination in front (e.g. Caddy/Traefik, or a cloud
  provider's HTTPS proxy).

## Troubleshooting

- **vLLM healthcheck takes a long time to go healthy** — expected; the
  300s `start_period` accounts for model download + weight loading on first
  boot. Check `docker compose logs -f vllm`.
- **CUDA OOM** — lower `GPU_MEMORY_UTILIZATION` and/or `MAX_MODEL_LEN` in
  `.env`, then `docker compose up -d`.
- **401 from nginx** — confirm the key in `client/.env`'s `NGINX_API_KEY`
  exactly matches an entry in `nginx/api_keys.map` (check with
  `python scripts/manage_api_keys.py list --show-full`); the client should
  send the raw key as `api_key` (the `Bearer ` prefix is added automatically
  by the OpenAI-compatible client).
- **Added/revoked a key but auth still behaves like before** — nginx doesn't
  watch `nginx/api_keys.map` for changes; run
  `docker compose exec nginx nginx -s reload` (or pass `--reload` to
  `manage_api_keys.py`) after every change.
- **GPU not detected in container** — verify `nvidia-smi` works on the host
  and the NVIDIA Container Toolkit is registered with Docker (see
  Prerequisites).
- **`client/example.py` hangs forever with no output** — add print
  checkpoints or run with `python -u example.py` to see which step it's
  stuck on. In practice this has always been one of:
  - Stuck at MLflow setup → check `docker compose logs mlflow`. If you see
    a repeating `sqlite3.OperationalError: unable to open database file`
    with growing retry backoffs, the `mlflow` container's data directory
    wasn't created before the server started — `docker compose up -d
    --force-recreate mlflow` after confirming `docker-compose.yml`'s
    `mlflow` command creates `/mlflow/db` and `/mlflow/artifacts` first.
  - Fails immediately with `openai.NotFoundError: ... model does not
    exist` → `client/.env`'s `MODEL_NAME` doesn't match the model vLLM is
    actually serving (root `.env`'s `MODEL_NAME`). They must match exactly.
  - Hangs on the actual inference call → test the endpoint directly first
    (see the `Invoke-RestMethod`/`curl` example above) to isolate whether
    it's vLLM/nginx or the Python client at fault.
- **See also** the Windows/WSL2 section above if you're running this via
  Docker Desktop.
