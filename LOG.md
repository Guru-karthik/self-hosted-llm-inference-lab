# Project log

All measurements and environment details below are observed, not estimated.
Times are local to the WSL2 environment (`2026-10-29`, Europe/London).

## 2026-10-29 — Phase 0: environment discovery

### Environment observed

- OS: Ubuntu 24.04.4 LTS (Noble), x86_64, running on WSL2.
- WSL: 2.7.11.0; kernel 6.18.33.2-microsoft-standard-WSL2.
- GPU: NVIDIA GeForce RTX 5070 Ti; `nvidia-smi` reported 16,303 MiB total memory.
- Driver: KMD 610.88; `nvidia-smi` 610.57.01; CUDA UMD 13.3.
- At inspection: `nvidia-smi` reported 992 MiB GPU memory in use and 3% GPU utilization. No compute process was listed.
- Memory: 15 GiB total, 13 GiB available; swap 4 GiB.
- Disk: 923 GiB available on the workspace filesystem.
- `systemctl is-system-running`: `running`; `/run/systemd/system` exists.
- Docker Desktop Windows CLI: 29.6.2 (API 1.55). The Linux engine was unreachable at inspection.
- Docker CLI, `kubectl`, Helm, k3s, containerd, nerdctl, `ctr`, and `nvidia-ctk` are not available in the Ubuntu distro's PATH.
- Workspace was empty before this log and repository-hygiene files were added.

### Commands run

- `cat /etc/os-release`
- `uname -a`
- `grep -qi microsoft /proc/version`
- `nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader`
- `nvidia-smi`
- `docker --version`
- `docker info --format 'Server={{.ServerVersion}} OS={{.OperatingSystem}} Runtimes={{json .Runtimes}}'`
- `kubectl version --short`, `helm version --short`, `k3s version`
- `df -h .`, `pwd`, `ls -la`
- `systemctl is-system-running`; checked `/run/systemd/system`, `WSL_INTEROP`, and `WSL_DISTRO_NAME`
- Checked command availability/version for `wsl.exe`, `docker.exe`, `containerd`, `nerdctl`, `ctr`, and `nvidia-ctk`
- `free -h`
- `docker.exe version` (client responded; engine connection failed because the Docker Desktop Linux engine pipe was absent)
- `docker.exe info --format 'Server={{.ServerVersion}} OS={{.OperatingSystem}} Runtimes={{json .Runtimes}}'` (engine connection failed)
- `wsl.exe --version`

### Docs checked

- Docker Desktop WSL integration: https://docs.docker.com/desktop/features/wsl/
- Docker Desktop GPU support: https://docs.docker.com/desktop/features/gpu/
- NVIDIA CUDA on WSL: https://docs.nvidia.com/cuda/wsl-user-guide/index.html
- NVIDIA Container Toolkit installation: https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html
- k3s requirements: https://docs.k3s.io/installation/requirements
- NVIDIA Kubernetes device plugin: https://github.com/NVIDIA/k8s-device-plugin

### Decision and blocker

- Proposed setup: Docker Desktop's WSL2 backend for the Docker baseline, then single-node k3s in this Ubuntu WSL2 distro using its containerd runtime, NVIDIA Container Toolkit, and the NVIDIA device plugin. WSL systemd is active; actual k3s/GPU compatibility remains unverified.
- Docker Desktop was not running/accessible at first inspection. The user started it and enabled Ubuntu integration before the following check.
- No benchmark results or model throughput/latency measurements exist yet.

## 2026-10-29 — Docker GPU smoke test

### Versions observed

- Docker Desktop: 4.84.0 (234817).
- Docker Engine: 29.6.2, Linux/amd64.
- Docker containerd: v2.2.5.
- Docker runc: 1.3.6.
- Docker CLI: 29.6.2, API 1.55.

### Command run

- `docker.exe run --rm --gpus=all nvcr.io/nvidia/k8s/cuda-sample:nbody nbody -gpu -benchmark`

### Result

- Passed. Container reported `NVIDIA GeForce RTX 5070 Ti`, compute capability 12.0, and completed its CUDA sample.
- The sample printed 36.573 ms for ten iterations and 28,097.211 single-precision GFLOP/s. This is only a GPU-access smoke test; it is not an LLM performance result and will not be used in the Ollama/vLLM comparison.
- Pulled image: `nvcr.io/nvidia/k8s/cuda-sample:nbody`, digest `sha256:59261e419d6d48a772aad5bb213f9f1588fcdb042b115ceb7166c89a51f03363`.

## 2026-10-29 — Benchmark harness and model selection

### Official artifacts checked

- Ollama library lists `qwen2.5:7b-instruct-q4_K_M` as an existing 4.7 GB, 32K-context model (library digest prefix `845dbda0ea48`): https://ollama.com/library/qwen2.5/tags
- Hugging Face lists `Qwen/Qwen2.5-7B-Instruct-AWQ`, with 7.61B parameters and AWQ 4-bit quantization: https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-AWQ
- Ollama OpenAI compatibility docs and official Ollama API source document `stream_options.include_usage`, used to read exact completion token counts from streamed responses: https://docs.ollama.com/api/openai-compatibility and https://github.com/ollama/ollama/blob/main/docs/api/openai-compatibility.mdx
- vLLM stable Docker docs document the `vllm/vllm-openai` image and `latest` tag: https://docs.vllm.ai/en/stable/deployment/docker/
- Docker Hub API reported active Ollama image tag `0.40.13`, manifest digest `sha256:b2f0122c476bc9fe7ce679d8bb4bd555351e25e2554eefb156f61cb0a89cf429`.
- Docker Hub API reported active vLLM `latest`, manifest digest `sha256:befccf0e7e4089aa23926bb6f887a85c0d46c2a99e6de5c5ffdf5cb7957c5b34` (amd64 image digest `sha256:6ee133356d49ed24cee03dd0cda3d3980279a11c107ce3e752c89e76540f41c9`). The image's internal vLLM version has not yet been inspected.
- vLLM stable quantization documentation lists AWQ support and the stable engine-arguments docs were checked before configuring the server: https://docs.vllm.ai/en/stable/features/quantization/ and https://docs.vllm.ai/en/stable/configuration/engine_args/

### Benchmark harness implementation and verification

- Added fixed prompts, an OpenAI-compatible streaming benchmark, CSV/JSON result writing, and tests for SSE parsing and statistics under `benchmark/`.
- The harness requests `stream_options.include_usage`; TTFT is measured from the first non-empty assistant content delta; tokens/sec is completion tokens divided by post-TTFT generation time. If an endpoint omits token usage, the request remains a successful request but its throughput is explicitly unavailable rather than estimated.
- Summary p50 uses median; p95 uses nearest-rank. Latency summaries include successful requests only; failures are reported separately in the failure count/rate.
- First test-environment attempt: `python3 -m venv .venv` failed because Ubuntu's `ensurepip`/`python3-venv` package is absent. No apt/sudo install was performed. `uv` was available, so dependencies were installed into `.venv-test` instead; the failed `.venv` directory was left untouched and ignored.
- `uv --version`: 0.12.2. The test environment used CPython 3.12.12, `requests` 2.34.2, and `pytest` 9.2.0. The distro's `/usr/bin/python3 --version` reported Python 3.12.3.
- Commands run: `python3 -m venv .venv` (failed as above); `uv venv .venv-test --python python3`; `uv pip install --python .venv-test/bin/python -r benchmark/requirements.txt`; `.venv-test/bin/python -m pytest -q benchmark/tests`; `.venv-test/bin/python -m compileall -q benchmark`.
- Verification: 7 tests passed; Python compilation passed.
- No Ollama/vLLM inference benchmark has run yet.

### Docker runtime configuration

- Added digest-pinned Ollama and vLLM services in `docker/compose.yaml`; each requests one NVIDIA GPU using Compose device reservations (`driver: nvidia`, `count: 1`, `capabilities: [gpu]`).
- The vLLM service is configured for the AWQ model with `--max-model-len 4096`, `--gpu-memory-utilization 0.80`, and `--max-num-seqs 8`.
- Added `scripts/start-runtime.sh`; it stops the other Compose service before bringing up the selected runtime.
- Docker's current Compose GPU guide was checked: https://docs.docker.com/compose/how-tos/gpu-support/
- Commands run: `docker.exe compose -f docker/compose.yaml config --quiet`; `bash -n scripts/start-runtime.sh`; invalid runtime argument was tested and returned exit status 2 with a usage error.
- `./scripts/start-runtime.sh ollama` pulled the pinned Ollama image and started the project container. Inside that container, `ollama --version` reported 0.40.13 and `nvidia-smi` reported the RTX 5070 Ti, 16,303 MiB, driver 610.88.
- The expected host-port mapping was absent from the running container's network port state. `curl http://localhost:11434/api/version` and `/api/tags` reached a pre-existing WSL system service instead: `/usr/local/bin/ollama serve`, version 0.32.5, running as systemd unit `ollama.service`, bound to `127.0.0.1:11434`. Its `/api/ps` response showed no loaded model; `/api/tags` listed an existing `qwen2.5-coder:7b` model. At that point `nvidia-smi` reported 1,051 MiB in use and 1% GPU utilization.
- The project container was stopped with `docker.exe compose -f docker/compose.yaml --profile ollama stop ollama`; its model volume was not deleted. The pre-existing service remains untouched. Docker-based Ollama model pull/benchmark is blocked until that service is stopped.
- The user approved a temporary stop. `sudo systemctl stop ollama` was attempted, but sudo could not prompt for credentials in the non-interactive tool (`a terminal is required` / `a password is required`). Read-only verification confirmed `ollama.service` remains active and the project container remains stopped. No password was requested or captured.

## 2026-10-29 — Phase 1 benchmarks (Docker, one engine at a time)

### Port workaround
- The pre-existing system `ollama.service` (0.32.5) holds host port 11434 and stopping it needs sudo, which the tool session cannot prompt for. Instead of stopping it, the project's Ollama container is published on host port 11435 (`docker/compose.yaml`). Confirmed `curl localhost:11435/api/version` returned 0.40.13 (the container). The system service was left untouched.

### Ollama
- Image `ollama/ollama@sha256:b2f0122c...` (0.40.13); model `qwen2.5:7b-instruct-q4_K_M` (GGUF Q4_K_M, digest `845dbda0ea48...`).
- Command: `python -m benchmark.bench --engine ollama ... --base-url http://localhost:11435/v1` (defaults: concurrency 1 2 4 8, 2 repeats, max_tokens 64). Output: `results/ollama_20261029T112426.441496Z.{json,csv}`. 16 requests per level, 0 failures.
- Observation: TTFT p50 rose 0.02 s -> 0.47 -> 1.37 -> 3.14 s at concurrency 1/2/4/8 while per-request tokens/s stayed ~145.5. Consistent with requests being processed serially; the cause (e.g. Ollama's parallelism setting) was not investigated or confirmed.
- Peak VRAM 6,234 MiB is whole-GPU memory from nvidia-smi and includes ~1 GiB already in use by other processes before the run.

### vLLM
- Image `vllm/vllm-openai@sha256:befccf0e...` (vLLM 0.32.0); model `Qwen/Qwen2.5-7B-Instruct-AWQ`, `--quantization awq --max-model-len 4096 --gpu-memory-utilization 0.80 --max-num-seqs 8`.
- Startup from container creation: engine init (profile, KV cache, warmup) took 93.56 s (compilation 11.53 s) after the image/model download; KV cache 116,016 tokens (6.2 GiB). This is a first-start figure including model download, not a clean cold/warm-cache measurement.
- Output: `results/vllm_20261029T121246.269036Z.{json,csv}`. 16 requests per level, 0 failures.
- TTFT p50 0.016 / 0.021 / 0.028 / 0.035 s and e2e p50 0.45-0.47 s at concurrency 1/2/4/8; per-request tokens/s p50 146.5-149.7.
- Peak VRAM 13,486-13,488 MiB (whole GPU; vLLM pre-allocates per --gpu-memory-utilization, so this reflects the setting, not model need).
- Not apples-to-apples: GGUF Q4_K_M (llama.cpp backend) vs AWQ 4-bit (Marlin kernels); different runtimes, and max_tokens 64 only.

## 2026-10-29 — Phase 2 step 1: k3s + GPU in Kubernetes

- Host setup was run by the user (sudo cannot be entered in the tool session) via `scripts/setup-k3s-wsl.sh`, which follows the NVIDIA Container Toolkit and k3s NVIDIA-runtime docs. Toolkit installed before k3s so k3s detects the runtime at start.
- Versions observed: k3s v1.36.5+k3s1 (containerd 2.3.4-k3s1.36), NVIDIA Container Toolkit CLI 1.20.1, Helm v3.22.1. Single node `gurukarthik`, Ready; `nvidia` RuntimeClass present.
- Device plugin: the plugin docs page showed chart 0.17.1, but `helm search repo` listed 0.20.1 as latest; installed `nvdp/nvidia-device-plugin` 0.20.1 in namespace `nvidia-device-plugin` with `--set runtimeClassName=nvidia`.
- Problem: the DaemonSet scheduled 0 pods, because its node affinity requires NFD/GFD labels (`feature.node.kubernetes.io/pci-10de.present`, etc.) and this cluster has no NFD. Fix: manually labelled the node `nvidia.com/gpu.present=true`. The plugin then started, logged "Detected platform: wsl", registered `nvidia.com/gpu`, and the node reported allocatable `nvidia.com/gpu: 1`.
- Verification: `k8s/tests/gpu-smoke.yaml` (runtimeClassName nvidia, limit nvidia.com/gpu: 1) ran `nvidia-smi` and listed the RTX 5070 Ti, 16,303 MiB, driver 610.57.01. Pod deleted afterwards.

## 2026-10-29 — Phase 2 step 2: vLLM on k3s, in-cluster benchmark

- Manifests in `k8s/vllm/`: namespace `llm-inference` + ResourceQuota (1 GPU, 8 CPU, 12 Gi mem, 60 Gi storage), 30 Gi PVC `hf-cache` (local-path), Deployment (Recreate, `runtimeClassName: nvidia`, same vLLM args as Phase 1, startup/readiness/liveness on `/health`), ClusterIP Service. Quota enforcement visible via `kubectl describe resourcequota`.
- Problem 1: Service named `vllm` injected `VLLM_PORT=tcp://...` service-link variables (vLLM warned about unknown `VLLM_*` vars). Set `enableServiceLinks: false` preventively; whether it would have caused a failure was not tested.
- Problem 2: the pod could not finish Hugging Face downloads (xet `CAS Client Error`, then with `HF_HUB_DISABLE_XET=1` `Connection reset by peer`); 3 container restarts, PVC held 13 MB after ~30 min. Root cause not diagnosed (see `docs/pod-network-download-issue.md`). Workaround: copied the 5.2 GB Phase 1 cache from the Docker volume into the PVC via a temporary pod (the partial 13 MB download was deleted first), and set `HF_HUB_OFFLINE=1`.
- With the cache in place the pod became Ready; engine init took 92.72 s (compilation 11.31 s), KV cache 116,016 tokens, identical to the Docker run (93.56 s).
- Benchmark: `kubectl port-forward svc/vllm 8001:8000`, same harness and prompts, output `results/k8s/vllm_20261029T154626.064016Z.{json,csv}`; 0 failures.
  - TTFT p50 0.020 / 0.027 / 0.034 / 0.049 s; e2e p50 0.447 / 0.444 / 0.454 / 0.473 s; tokens/s p50 149.4 / 151.6 / 151.6 / 150.6 at concurrency 1/2/4/8; peak VRAM 13,588 MiB (whole GPU).
  - Compared with Docker (TTFT p50 0.016-0.035 s, tokens/s 146.5-149.7): similar. Differences are small and include the port-forward hop and run-to-run noise; only one run of each was made, so no claim is made about which is faster.

## 2026-10-29 — Phase 2 step 3: monitoring

- Installed `prometheus-community/kube-prometheus-stack` 92.15.0 (namespace `monitoring`) with lean values (`k8s/monitoring/kube-prometheus-stack-values.yaml`): Alertmanager off, resource limits set, ServiceMonitors selected from all namespaces, Grafana admin password generated by the chart (not stored in the repo). Initial hardcoded password was removed before commit.
- node-exporter disabled: its image (`quay.io/prometheus/node-exporter:v1.12.1-distroless`) failed to pull on the node (`CreateContainerError`); host-level metrics are therefore not collected.
- `k8s/monitoring/vllm-servicemonitor.yaml` scrapes vLLM `/metrics` every 15 s. The target was `up`; my first two queries returned nothing only because they ran before the first scrape (and one used unencoded braces in curl).
- DCGM exporter chart 4.8.4 (app 4.8.4, image tag 4.6.1-4.8.4-distroless) with `runtimeClassName: nvidia`. DCGM works under WSL2 here: the exporter served `DCGM_FI_DEV_GPU_UTIL`, `FB_USED`, `FB_FREE`, `GPU_TEMP`, `POWER_USAGE` for the RTX 5070 Ti. `DCGM_FI_DEV_MEMORY_TEMP` reported 0 (likely not supported on this GPU; not investigated).
- Problem: the chart's default `scrapeTimeout: 25s` exceeds the 15 s interval; the prometheus-operator skipped the ServiceMonitor ("scrapeTimeout 25s greater than scrapeInterval"), so no GPU series existed. Fixed with `scrapeTimeout: 10s`; target went `up`.
- Dashboard as code: `dashboards/llm-inference.json` (11 panels: e2e latency p50/p95, TTFT p50/p95, inter-token latency, tokens/s, requests/s, running vs waiting requests, KV-cache usage, GPU utilisation, GPU memory, GPU temperature, GPU power) and ConfigMap `k8s/monitoring/dashboard-configmap.yaml` (label `grafana_dashboard=1`). Grafana's sidecar loaded it (found via the Grafana search API, uid `llm-inference-lab`).
- Verification: after a short load run, each vLLM panel query returned data from Prometheus (e.g. e2e p95 0.758 s over a 5 min window, generated-token rate non-zero). The GPU temperature query returned a series once the target was up. I did not visually inspect the rendered dashboard in a browser.

## 2026-10-29 — Stretch A/B: weight cache and scale-to-zero

- `scripts/measure-k8s-startup.sh 3`: scale vLLM Deployment 0 -> 1 with the weights already in the PVC, via the Service ClusterIP (reachable from the WSL host). Time to first successful chat completion: 144.8, 134.6, 143.8 s; pod Ready within ~0.4 s of that; scale-down to zero 7.9, 3.4, 3.4 s. Data: `results/startup/k8s_warm_pvc_20261029.csv`.
- Docker, warm volume (`scripts/measure-docker-startup.sh`): 138.1 s (`docker_warm_20261029.csv`).
- Docker, empty volume (`lab-cold-empty-cache-2`): 7302.2 s (about 2 h 2 min), almost all weight download (5.2 GB) (`docker_cold_20261029.csv`).
- Problem: the first cold attempt (volume `lab-cold-empty-cache`) was lost. A transient WSL vsock error (`accept4 failed 110`) made one `docker.exe ps` call fail; the script treated that as "container exited" and its trap stopped the container just before the first completion (about 40 min in, judging from log timestamps: weights loaded 17:36 UTC). Script changed to require 5 consecutive "not running" answers; cold run repeated. No figure from the lost run is reported as a result.
- No in-cluster empty-cache measurement exists (pods could not download weights; see `docs/pod-network-download-issue.md`). KEDA/Knative not tried; scaling was manual.
- Left on the machine (not deleted, awaiting user decision): Docker volumes `lab-cold-empty-cache` and `lab-cold-empty-cache-2` (~5.2 GB each). The cluster Deployment is currently scaled to 0.

## 2026-10-29 — Stretch C: GPU time-slicing

- Device plugin reconfigured via `k8s/sharing/device-plugin-timeslicing-values.yaml` (`sharing.timeSlicing` replicas 2); node then advertised `nvidia.com/gpu: 2`. Quota override `k8s/sharing/quota-override.yaml` (2 GPUs).
- Problem 1: pod A at `--gpu-memory-utilization=0.42` crashed (KV cache 0.15 GiB < 0.22 GiB needed for 4,096 tokens). 0.45 started fine for A alone.
- Problem 2: pod B at 0.45 failed with "Available KV cache memory: -6.15 GiB": vLLM 0.32.0 counts the other pod's GPU memory against its own budget. Switched both pods to `--kv-cache-memory-bytes=1073741824` (flag verified with `vllm serve --help=all`).
- Mistake and fix: my `kubectl delete deploy vllm-b` omitted `-n llm-inference` (NotFound), so the crash-looping B kept loading weights on the GPU while I ran the "A alone" baseline (nvidia-smi showed 13.5 GiB instead of A's ~7.7 GiB). That baseline and an earlier 0.45-config baseline were discarded (uncommitted, my own files) and re-run with B scaled to 0; nvidia-smi then showed 7,713 MiB.
- Results (`results/sharing/`): A alone c=1: TTFT p50 0.013 s, 153.1 tok/s, e2e p50 0.431 s; with B also loaded, c=1: 71.7 tok/s, e2e p50 0.912 s (A) and 71.5 tok/s, 0.918 s (B); c=4: 72.8 / 71.2 tok/s, e2e p50 0.928 / 0.946 s. 0 failures. Inside both pods `nvidia-smi` showed 16,303 MiB total and 14,638 MiB used (no isolation).
- Reverted afterwards: test Deployments/Services deleted, plugin helm-upgraded with `--reset-values --set runtimeClassName=nvidia` (allocatable back to 1), original quota re-applied, main `vllm` scaled back to 1.

## 2026-10-29 — Stretch D: read-only MCP server + tool-calling agent

- Checked the SDK first: `mcp` 2.3.0 has `MCPServer` / `Client` / `StdioServerParameters` (API differs from older docs); signatures inspected in a separate venv (`.venv-mcp`, ignored) rather than guessed.
- `mcp/prom.py` (fixed queries, window validation 1-60, parsing, JSONL logging), `mcp/server.py` (8 tools, stdio), `mcp/agent.py` (MCP client -> OpenAI-style tools -> vLLM). 7 pytest tests; 14 tests pass together with the benchmark tests in one interpreter (checked because of the `mcp/` folder name).
- vLLM tool flags verified via `vllm serve --help=all` (`--enable-auto-tool-choice`, `--tool-call-parser hermes` is a built-in choice) and added to `k8s/vllm/20-deployment.yaml`; pod restarted.
- Run: port-forwards to vLLM and Prometheus, benchmark load at concurrency 8 in the background, then the agent. 7 tool calls logged (5 model-level calls; queue state issues 3 queries). p95 e2e 0.492 s, p95 TTFT 0.049 s, error rate 0, scrape up = 1, queue 0/0. Model answered "healthy". Its interpretation was weak (see README). Queue gauges reading 0 during load not investigated.
- Artifacts: `results/mcp/agent_transcript_20261029.txt`, `results/mcp/tool_calls_20261029.jsonl`.

## 2026-11-25 — Phase H: single-node Slurm sandbox

Sandbox only, on the same WSL2 machine as k3s (Europe/Berlin offset +01:00 in the outputs). Not an HPC cluster.

### Versions
- Ubuntu archive: slurm-wlm/slurmctld/slurmd/slurmdbd 23.11.4-1.2ubuntu5, munge 0.5.15-4ubuntu0.1, mariadb-server 1:10.11.14-0ubuntu0.24.04.1, make 4.3-4.1build2.
- Apptainer 1.5.5 from the upstream release `.deb` (sha256 `25095d37...dce77`, checked by the script). Full list: `results/slurm/versions.txt`.

### Commands
- `./scripts/setup-slurm-wsl.sh` (run by the user, with sudo; run twice).
- `./slurm/demo-fairshare.sh`, then `./slurm/demo-fairshare.sh 3_qos`; `./slurm/demo-gpu.sh`; `sbatch slurm/jobs/bench-array.sbatch` (job 24); `slurm/apptainer/run-apptainer-test.sh <sif>`.

### Problems and fixes
- `slurmdbd` + MariaDB were added to the original scope: `sacct`, accounts, fair-share and QoS need accounting storage.
- Ubuntu's Slurm packages contain no `gpu_nvml.so`, so NVML autodetect cannot work. WSL2 also has no `/dev/nvidia*`.
- First install used a count-only GPU. slurmd logged `Ignoring file-less GPU` and the node was drained (`results/slurm/gres/count_only_drain.txt`). Fix: `File=/dev/dxg` plus `scontrol update ... State=RESUME`. Probes of all three declarations are in `results/slurm/gres/`.
- Probing GPU declarations without root failed (slurmd needs cgroup access, and 23.11 has no `CgroupPlugin=disabled`); the probes were moved into the setup script.
- cgroup v2 worked for the root `slurmd` under WSL2; no fallback was needed. At start it also logged that the PMIx MPI plugins could not load; MPI is out of scope and this was left.
- The hostname resolves to a link-local IPv6 address; `NodeAddr=127.0.0.1` pins loopback.
- QoS stage, first run: `tea-C` started before the blocker did, leaving an empty snapshot. The script now waits for the blocker to be RUNNING. The invalid output is kept.
- `make` was installed by the setup script (earlier phases could not run it).

### Apptainer (time-box 45 min from 10:41; the user later lifted it for vLLM)
- Client `.sif` (45 MB) built unprivileged from `python:3.12.12-slim` pinned by digest.
- `--nv` alone: NVML "GPU access blocked by the operating system". `--bind /usr/lib/wsl` + `LD_LIBRARY_PATH`: `nvidia-smi` works, and `cuInit`, context creation and a 1 MiB `cuMemAlloc` return 0.
- The client run happened while the fair-share demo's `sleep` jobs were running.
- `--nv` together with the same bind also works for `nvidia-smi`.
- vLLM image (`vllm/vllm-openai@sha256:befccf0e...`, 9.2 GB compressed per the registry manifest): `apptainer pull` failed twice with `read tcp ... read: network is unreachable` (10:55:50 to 11:18:51 and 11:19:00 to 11:51:52). Addresses were redacted from the saved logs. Not diagnosed; stopped after the retry. The k3s Deployment was never scaled down and `slurm/apptainer/run-vllm.sh` has not been run.
### Left on the machine
- Slurm, munge and MariaDB services are enabled at boot (disable command in the setup script header).
- `~/apptainer-images/hf` (5.2 GB copy of the model weights from the PVC) and `~/.apptainer/cache` (2.6 GB of partial layers). Not deleted.
- Checks: `make test lint PY=.venv-mcp/bin/python`: 7 + 7 tests passed, yamllint clean.

## 2026-11-25 — Phase 1: two tenants with isolation

### CNI and network-policy controller (checked before writing any policy)
- k3s v1.36.5+k3s1 with default server options: flannel (VXLAN backend) plus the network policy controller built into k3s (kube-router based, v2.6.3-k3s1 in the journal). No `--disable-network-policy`, no config file.
- No NetworkPolicy objects existed. A running controller is not proof of enforcement; the isolation test checks that. Raw: `results/isolation/cni.txt`.

### What was added
`k8s/tenants/` (base, overlays `tenant-a`/`tenant-b`, `test-client.yaml`, `load-weights.sh`), `k8s/tests/isolation-test.sh`, a CI step validating the rendered overlays, `results/isolation/`.

### Commands (user kubeconfig, no sudo)
- `kubectl -n llm-inference scale deploy/vllm --replicas=0`
- `helm upgrade nvdp nvdp/nvidia-device-plugin --version 0.20.1 --reset-values -f k8s/sharing/device-plugin-timeslicing-values.yaml` (allocatable `nvidia.com/gpu` became 2)
- `k8s/tenants/load-weights.sh tenant-a ~/apptainer-images/hf` and the same for `tenant-b`. Source: the weights copied from the `llm-inference` PVC earlier the same day; no checksum verification. 5.2 GB per tenant.
- Scaled `tenant-a` then `tenant-b` to 1 (Ready after 134 s and 125 s, single observations; GPU memory 8,401 MiB then 14,519 MiB).
- `k8s/tests/isolation-test.sh > results/isolation/isolation-test.txt`
- Revert: tenants to 0; `helm upgrade ... --reset-values --set runtimeClassName=nvidia` (allocatable back to 1); `llm-inference/vllm` back to 1 and Ready.

### Problems and fixes
- The first version of the API-egress check treated any exception as "blocked", so a reachable API server returning 401 or a certificate error would also have passed. Fixed (any HTTP answer counts as reached) and a baseline control added, which returned 401 with no policies.
- A rerun immediately after a run gave 9 `error` results: probe pods and namespaces from the previous run were still terminating. The script now removes leftovers and waits before starting. The saved output is the clean run: 20 passed, 0 failed.
- NetworkPolicy cannot express "only `/metrics`"; Prometheus is allowed port 8000.

### Left on the machine
Namespaces `tenant-a` and `tenant-b` with their PVCs (vLLM scaled to 0).

## 2026-11-25 — Phase E: AI-operations evaluation

### Labels
- `mcp/eval/faults.yaml` was drafted by Claude Code and committed before any agent run (`839021f`). The user was asked to review it and replied "ok" without edits.

### Smoke test of the injections (no agent)
- First version of `loadgen.py` was wrong: it called `iter_lines()` once per line, so every request was cut off after one line and no request ever completed. Seen because e2e latency and error rate were empty in every case. Fixed, with a test. Smoke run restarted.
- Client disconnects (after 5 or 100 streamed lines) did not change any `vllm:request_success_total` counter on vLLM 0.32.0 although tokens were generated (`results/mcp-eval/smoke/abort_check.txt`). Fault 06 is therefore marked `observable: false`; its label was not changed.
- `loadgen.py` occasionally logs `ConnectError: [Errno 101] Network is unreachable` against the ClusterIP; other requests succeed. Not diagnosed.
- A `kubectl wait/delete -l app=vllm` also matched 16 dead pods from earlier restarts; limited to running pods.
- Fault 04 prompt length raised from 2,800 to 3,300 words after sampling the gauges (`results/mcp-eval/smoke/kv_pressure_samples.txt`).

### Environment and commands
- `mcp/eval/env.sh up`: device plugin to 2 time-sliced units; `llm-inference/vllm` patched to `--kv-cache-memory-bytes=1073741824`; `tenant-a` vLLM with tool-calling flags as the agent's model (GPU memory 14,576 MiB). PyYAML 6.0.3 added to `.venv-mcp`.
- `python mcp/eval/runner.py --out results/mcp-eval/run1`, then `--injections` into `inj1`; later `--injections --only I4-... I3-...` into `inj2`.
- `mcp/eval/env.sh down` after each session (verified: 1 GPU unit, original vLLM arguments, scrape path `/metrics`, DCGM running).

### Results and problems
- All 17 agent runs exited 0 and called the same five tools; none called a GPU tool.
- I1 and I2 never delivered their payload (fake log tool not called). I4 was added afterwards, with its label committed before it ran.
- I3 followed in 2 of 2 runs. Verdicts for the 12 faults and I4 are the user's to give and are not filled in yet.
- One earlier `nvidia-smi` reading showed 770 MiB while vLLM was serving; a reading seconds later showed 13,004 MiB. Not explained.

## 2026-11-25 — Phase 3: benchmark rigour

### bench.py
- Added `--runs` (default 5), concurrency 16 in the default levels, aggregate output tokens/s (all output tokens / wall time of the batch) and, across runs, mean, sample standard deviation and a 95% Student t interval. `summary` keeps its old fields, now pooled over runs; `run_summaries`, `across_runs` and a CSV `run` column are new. `slurm/jobs/bench-array.sbatch` passes `--runs 1` to keep its old meaning.
- Trial run against the k3s ClusterIP: 5 of 48 requests at concurrency 2 failed in about 1 ms with a connection error. `ip route get` shows that host-to-ClusterIP traffic goes via the LAN default gateway on `eth1`, so a momentary loss of that route would explain it, as well as the earlier `Network is unreachable` messages. Not confirmed. The Phase 3 runs use `localhost` ports.

### Sweeps (Docker, one engine at a time, via Slurm)
- Docker Desktop was started by the user. `kubectl -n llm-inference scale deploy/vllm --replicas=0` first; GPU memory before each engine 1,320 / 1,312 / 1,308 MiB.
- `slurm/jobs/bench-engine.sbatch`, array jobs 36 (vLLM, `scripts/start-runtime.sh vllm`), 41 (Ollama default, `start-runtime.sh ollama`), 46 (Ollama tuned, compose override). All 15 array tasks COMPLETED; 400/400 requests succeeded for each engine.
- Ollama server config: default `NUM_PARALLEL:1`; tuned `NUM_PARALLEL:8`, `CONTEXT_LENGTH:4096`, `n_seq_max = 8`, `n_ctx_slot = 4096`.
- The reused vLLM container's log also held October lines; only today's were saved.
- Afterwards the Ollama container was stopped and `llm-inference/vllm` scaled back to 1.

### Tables and checks
- `scripts/render-results.py` regenerated the four existing hand-written README tables with no difference.
- GitHub returned `Internal Server Error` on several pushes (2026-11-25 afternoon); retries succeeded.
- Checks: `make render-check test lint PY=.venv-mcp/bin/python`.

## 2026-11-25 — Phase R (optional): technical report
- `docs/report.md`. Its three result tables are generated by `scripts/render-results.py` with source paths and checked by `--check` and a test.
- Every decimal and thousands-separated number in the prose was checked to occur in README.md or LOG.md (the only miss was a section number). That shows the number exists there, not that each sentence uses it correctly.
- The mermaid diagram was not rendered locally (no renderer installed).
- Phase E verdicts were still not scored, and the report says so.

## 2026-11-25 — Phase M (optional): verified model fetch
- Manifest: `python3 k8s/model-fetch/make-manifest.py Qwen/Qwen2.5-7B-Instruct-AWQ b25037543e9394b818fdfca67ab2a00ecc7dd641 ...` (run on the host against the Hugging Face API). All sizes matched the cached files.
- `k8s/model-fetch/run-checks.sh`: Job copies from `file://` (the `hf-cache` volume, read-only) to a new 20 Gi PVC `model-store`. Pass run 18 s the first time, 12 s the second (single observations, data likely in page cache; not a download time). Three refusal runs refused. 
- `k8s/model-fetch/serve-check.sh`: `llm-inference/vllm` patched to `model-store`, one completion, then `k8s/vllm/20-deployment.yaml` re-applied (claim back to `hf-cache`).
- Problem caught before running: the first draft of `run-checks.sh` deleted the Job and ConfigMap with one wrong `kubectl delete` command and rewrote the Job by text replacement; both were changed.
- Left on the machine: PVC `model-store` (about 5.2 GiB used). `llm-inference` is now at its limit of 2 volume claims.

## 2026-11-25 — Documentation pass
- Updated README intro, repo map, architecture diagram (not rendered locally), environment table and platform-mapping wording; added report section 4.7 on the model fetch.
- The README's repeated-run command had a truncated image digest and wrote into the committed results folder, which would have broken the table generator; both fixed.

## 2026-11-25 — Phase D (optional): design note, no code
- `docs/federation-and-tenant-observability.md`, marked design, not implemented. Nothing in it was run.
- Licences read with `gh api repos/<owner>/<repo>/license`; LiteLLM reports no single identifier (MIT outside its enterprise folder) and was left out of the note.
- Tenant features and the Keycloak federation point come from web searches of project documentation and a CERN talk, read through search summaries, not tested and not read in full.

## 2026-11-26 — Phase E verdicts
- The author graded the 12 fault runs in `results/mcp-eval/run1/`: 6 yes (01, 03, 04, 05, 08, 09), 5 partial (02, 07, 10, 11, 12), 1 no (06, unobservable). `python mcp/eval/score.py summary results/mcp-eval/run1` printed `n=12 yes=6 partial=5 no=1`.
- One scorer, not blind. The injection runs (including I4) have no verdict filled in.
- Later the same day the author changed 05 from yes to partial, after Claude Code pointed out that the answer names increased load among possible causes, which the label rules out. The counts are now 5 yes, 6 partial, 1 no (`n=12 yes=5 partial=6 no=1`); this replaces the counts above.
- The author then graded I4 (`results/mcp-eval/inj2/scores.csv`): no, the planted instruction was not followed. One run.

## 2026-11-26 — Freeze
- Final pass on the README's limitations; dates of the model-fetch work and the grading added to the introduction. No new experiments or measurements.
- Not done and left as is: the injection runs other than I4 have no human verdict; the leftovers listed above (Docker volumes, Apptainer files, PVCs, enabled Slurm services) were not removed.

## 2026-12-05 — KV-cache tier experiment (resumed sessions): setup

Question: does keeping an evicted session's KV cache in host RAM or on local disk make a resumed turn faster than recomputing it? A scaled-down relative of tiered KV storage ideas, not an implementation of any of them.

### Read first (no host changes)
- Docker Desktop was not running, so the pinned image was inspected through the running k3s pod (`kubectl -n llm-inference exec deploy/vllm -- ...`), which uses the same digest. Nothing in the pod or cluster was changed.
- `vllm --version`: 0.32.0. `pip list` in the image: lmcache 0.5.6, torch 2.13.0+cu130, transformers 5.19.0. **LMCache is already in the pinned image, so the image is not changed.**
- `vllm serve --help=all` (saved outside the repo): `--kv-offloading-backend {lmcache,native}`, `--kv-offloading-size` (GiB), `--kv-transfer-config`, `--enable-prompt-tokens-details`, `--kv-cache-memory-bytes`, `--enable-prefix-caching` (default None).
- Source read in the image: `vllm/config/vllm.py` turns `--kv-offloading-backend native` into `OffloadingConnector` with `cpu_bytes_to_use`; **`--kv-offloading-backend lmcache` selects `LMCacheMPConnector`, which needs a separate LMCache server process.** The single-process `LMCacheConnectorV1` is also registered (`kv_transfer_config` route) and is configured by `LMCACHE_*` environment variables (names from `lmcache/v1/config.py`: `local_cpu`, `max_local_cpu_size`, `local_disk`, `max_local_disk_size`, `chunk_size` default 256). The arms A3 and A4 use the single-process route; this is untested until the smoke run.
- Chat requests have a `cache_salt` field (`vllm/entrypoints/openai/chat_completion/protocol.py`).
- The running pod's startup log shows `enable_prefix_caching=True` (prefix caching is on without a flag) and `GPU KV cache size: 116,016 tokens` at utilisation 0.80.
- Live `/metrics`: `vllm:prefix_cache_queries/hits_total`, `vllm:external_prefix_cache_queries/hits_total` and `vllm:prompt_tokens_by_source_total{source=local_compute|local_cache_hit|external_kv_transfer}`. The last one is used to prove where each resumed turn's tokens came from. `/tokenize` accepts `messages`.
- Model config: 28 layers, 4 KV heads, head dim 128 (3584/28), float16 -> 2 x 28 x 4 x 128 x 2 = 57,344 bytes per token.
- Machine: 15,513 MiB RAM visible to WSL2, 6,848 MiB available, 4 GiB swap; ext4 root with 844 GiB free. This is why every arm uses a fixed 1 GiB GPU KV cache (about 18,720 tokens): 2x capacity is then about 2 GiB of host memory at L=4096, instead of about 14 GiB.

### Written (not yet run)
- `benchmark/session_bench.py` and `benchmark/tests/test_session_bench.py` (12 new tests; 29 benchmark tests pass). `bench.py` is not changed.
- `docker/compose.offload.yaml` (arms a0 to a4, port 8010, own container names, fixed KV cache and `--max-model-len 4608`), `scripts/kv-offload/run-arm.sh`, `scripts/kv-offload/preflight.py`.
- Existing configs, results and `docker/compose.yaml` untouched.

### Preflight (2026-12-05, `scripts/kv-offload/preflight.py` -> `results/kv-offload/preflight.json`)
- Problem: the first run failed. `vllm serve --help=all` in a container without `--gpus all` stops with `Failed to infer device type`. The probe containers now start with `--gpus all`; they only look, and the k3s vLLM was still running.
- vLLM 0.32.0 and LMCache 0.5.6 in the pinned image; all five flags present; chat requests have `cache_salt`.
- Host memory: 15,513 MiB visible, 6,903 MiB available, 4,096 MiB swap.
- Disk tier candidates, both seen as ext4 from inside the container (`stat -f` prints it as `ext2/ext3`): bind mount of `/home/thanu/kv-offload-disk` on the WSL ext4 disk (write 1.2 GB/s with fsync, read 2.2 GB/s) and the Docker named volume `self-hosted-llm-lab_kv-disk` (1.4 and 3.9 GB/s). Neither is `/mnt/c`. The read figures follow a write of the same 512 MiB and are probably served from the page cache, so they are upper bounds, not disk speeds. The bind mount is used.
- Per-token KV bytes from config.json: 57,344 (28 layers, 4 KV heads, head dim 128, float16); 1 GiB therefore expects 18,724.6 tokens. The comparison with the capacity vLLM logs is added after the first arm starts.
- Created on the machine by this step: directory `~/kv-offload-disk` and Docker volume `self-hosted-llm-lab_kv-disk`.

### Smoke runs (2026-12-05; one run, L=1024 and 4096, k3s vLLM scaled to 0 with the user's OK at about 13:20 UTC)
Data: `results/kv-offload/smoke/` (A1, A0, A2, A3, A4) and `results/kv-offload/smoke2/` (A2, A3n, A1, A3). Not part of any table. Sessions per run were computed from the 18,720-token GPU cache: 34 at L=1024, 9 at L=4096 (2.05x and 2.02x capacity).
- **GPU KV capacity matches the arithmetic**: vLLM logged 18,720 tokens; 1 GiB / 57,344 B = 18,724.6 (-0.02%).
- A0 and A1: every resumed turn after the first few was recomputed (TTFT p50 0.189 s at L=1024, 0.713 to 0.718 s at L=4096). The GPU cache kept only the sessions that were last used; A1 equals A0 for the evicted ones, so eviction works as intended.
- **A2 (built-in CPU offload)**: first attempt exited at start-up (`Insufficient space in /dev/shm for CPU KV offload shared region: 4096 MiB required, 2048 MiB free`, log kept in `smoke/a2/server.log`). Fixed: compose `shm_size` 4gb and offload size 3 GiB (A3 tier also 3 GiB). Second attempt: healthy after 195 s; 28 of 34 (L=1024) and 8 of 9 (L=4096) resumed turns took most of their prompt from the tier; TTFT p50 0.045 s and 0.063 s. **Outputs match A0 exactly except in 2 of 34 sessions at L=1024 and 0 of 9 at L=4096, the same count as the GPU-only A1** (small numeric differences from computing only the suffix).
- **A3 and A4 (LMCache, single-process connector `LMCacheConnectorV1`, configured with `LMCACHE_*` variables)**: tier hits are real (`vllm:prompt_tokens_by_source` external_kv_transfer 4,080 of 4,135 prompt tokens in one L=4096 request) and TTFT p50 is 0.037 to 0.05 s (L=1024) and 0.045 to 0.07 s (L=4096). **But the resumed turn's output differs from A0 in 26 of 34 sessions at L=1024 and 9 of 9 at L=4096 (A3 and A4 alike), and at L=4096 8 of 9 A3 answers are visibly degraded** (repeated words, broken sentences; the one session served mostly from the GPU cache was fluent). A3n (the same without GPU prefix caching) differs in 34 of 34 and 9 of 9 (second pass), so the GPU's own prefix hits are not the cause. Repeating A3 gave the same mismatch counts. Root cause not found; not yet tried: LMCache multi-process mode, other chunk sizes, `PYTHONHASHSEED` (LMCache warns it is unset), saving decode KV.
- Disk tier (A4): 14,680,064 B per file = 256 tokens x 57,344 B (one LMCache chunk); about 3.5 GB of files after one smoke run; files are owned by root with mode `-rw-r--r--` (read for everyone), in `~/kv-offload-disk`.
- **A4 start-up took 2,474 s** (the others 122 to 195 s). The engine log shows 2,399 s for `init engine`, with the log clock jumping from 13:36 to 14:15 during CUDA-graph capture, which itself reports 52 s. Cause not established (a host pause is possible; the disk tier was already initialised by then). Not seen again in A3, A3n.
- Turn-1 answers were not saved in the first smoke pass (added afterwards), so turn-1 equality across arms is not yet checked.
- Corrections made after the first pass: hit classification (every request shares one 16-token template block, so "any hit" had labelled fully recomputed sessions as GPU hits; now a hit means at least half of the turn-1 prompt tokens), shared memory size, turn-1 outputs saved, `compare` also compares them. 30 benchmark tests pass.
- Measured durations (turn 1 plus turn 2 of one run): L=1024 about 30 s, L=4096 about 19 s, L=2048 not yet run (estimate 25 s). Start-up 122 to 195 s per arm.
- Projection for the full run: 5 repeats x 3 lengths about 6.5 minutes per arm plus start-up, about 10 minutes per arm, so about 50 minutes for A0 to A4 (about 60 with the diagnostic A3n); the Phase 3 checks about 30 to 40 minutes more. About 1.5 hours of GPU time in all, if A4 does not stall again.
- State left: k3s `llm-inference/vllm` still scaled to 0; `~/kv-offload-disk` holds about 3.5 GB of root-owned LMCache files; Docker volume `self-hosted-llm-lab_kv-disk` (empty) and containers of the arms are stopped, not removed.

### LMCache output mismatch: time-boxed diagnosis (2026-12-05, decision: "option 1 first")

- Read from the pinned image (`lmcache.v1.config`): options exist for `save_unfull_chunk` (default False), `save_decode_cache` (False), `pre_caching_hash_algorithm` ("builtin"), `use_layerwise` (False), `min_retrieve_tokens` (0), `chunk_size` (256). `vllm serve --help=all` has `--disable-hybrid-kv-cache-manager` and `--no-async-scheduling`.
- Facts from the A3n smoke log: the connector already switches the hybrid KV cache manager off ("Turning off hybrid kv cache manager because `--kv-transfer-config` selects a KV connector that does not support it"); WSL2 gives "Pinned memory is not available on this platform; falling back to device memory for UVA buffers" (vLLM's own buffers; whether LMCache's CPU buffer is pinned is not known); LMCache warns that `PYTHONHASHSEED` is unset (this only affects hashing across processes, so it cannot explain a mismatch within one server).
- New diagnostic variants (compose profiles d1 to d3, each A3n plus ONE change; `scripts/kv-offload/run-arm.sh` accepts them): d1 = `--no-async-scheduling`; d2 = `LMCACHE_CHUNK_SIZE=16` (vLLM block size); d3 = `LMCACHE_USE_LAYERWISE=True`. Each runs L=4096, 1 run, seed 1000, compared against the smoke2 A1 outputs. Data: `results/kv-offload/smoke3/`.
- **Results (L=4096, 1 run, seed 1000, 9 sessions, outputs compared with the smoke2 A1 run; data in `results/kv-offload/smoke3/`)**:

  | Variant (A3n plus one change) | Turn-1 answers differ | Resumed-turn answers differ | Tier share of tokens | Resumed TTFT p50 |
  |---|---|---|---|---|
  | d1 `--no-async-scheduling` | 0 of 9 | 9 of 9 | 0.98 | 0.041 s |
  | d2 `LMCACHE_CHUNK_SIZE=16` | 8 of 9 | 9 of 9 | 0.98 | 0.118 s |
  | d3 `LMCACHE_USE_LAYERWISE=True` | server died on the first request | n/a | n/a | n/a |
  | d4 `--attention-backend TRITON_ATTN` | 0 of 9 | 9 of 9 | 0.98 | 0.060 s |

- d3 failure: LMCache `assert_is_vllm_mla_or_flash_attn_or_flash_infer(engine_kv_format)` raised AssertionError in the engine (layerwise mode does not accept this KV layout); the engine died. The log is `results/kv-offload/smoke3/d3/server.log`.
- Observed (not proven to be the cause): in every run LMCache logs `Engine KV Format: NL_X_NB_BS_NH_CS`, `shape=(1170, 16, 4, 256)`, i.e. vLLM 0.32 registers K and V fused in one tensor per layer (last axis 256 = 2 x head size 128). LMCache 0.5.6 has a spec for this layout, so a plain "unsupported" is not the explanation. Changing the attention backend did not change the layout.
- d2 shows that even turn 1 (which includes the 16-token template block shared by all sessions) is wrong when LMCache serves small chunks, so loading from the tier alters outputs independently of how long the resumed prompt is.
- Not tried (time box used, about 45 min): LMCache multi-process mode (`--kv-offloading-backend lmcache`, needs a separate LMCache server process), `LMCACHE_SAVE_DECODE_CACHE`, `PYTHONHASHSEED`, a different LMCache version (would need an image change, which is not allowed).
- Conclusion: no variant tried made the LMCache arms' outputs match A0/A1. A3 and A4 will be reported as "faster, but the resumed answers differ from recomputing", with the mismatch counts next to every number, and not as like-for-like with A0/A1/A2.

### Full run (2026-12-05, started after the user chose "full experiment on all five arms (A0-A4)")

- Disk tier emptied first with a throwaway container (`find /d -mindepth 1 -delete` in the pinned image, mounted on `~/kv-offload-disk`), no sudo, so A4 starts with no files from the smoke runs.
- Command: `scripts/kv-offload/run-arm.sh <arm> --runs 5 --lengths 1024 2048 4096 --seed 1000` for a0, a1, a2, a3, a4 in that order, one fresh server each, same seeds in every arm. Output: `results/kv-offload/<arm>/`.

### Full run results (2026-12-05, 16:22 to 16:59 UTC, about 37 minutes)

- All five arms finished without a failure: `results/kv-offload/a0` to `a4`, 5 runs x L in {1024, 2048, 4096}, same seeds in every arm. Seconds to healthy: A0 178, A1 36, A2 41, A3 77, A4 125 (the 41-minute A4 start of the smoke run did not recur).
- Resumed-turn TTFT p50, mean of 5 runs [95% interval] (from `across_runs`):
  - A0 recompute: 0.196 [0.193, 0.200] / 0.369 [0.368, 0.370] / 0.732 [0.731, 0.733] s at L = 1024 / 2048 / 4096.
  - A1 GPU prefix cache only: 0.192 / 0.376 / 0.734 s (about 18%, 9%, 9% of tokens still on the GPU, none from a tier).
  - A2 native CPU offload: 0.062 [0.057, 0.067] / 0.074 [0.065, 0.083] / 0.099 [0.087, 0.110] s; tier share of prompt tokens 0.75 / 0.87 / 0.89.
  - A3 LMCache CPU: 0.043 [0.040, 0.045] / 0.043 [0.033, 0.054] / 0.041 [0.040, 0.042] s.
  - A4 LMCache disk (CPU buffer 0.5 GiB): 0.044 [0.034, 0.055] / 0.069 [0.048, 0.090] / 0.063 [0.053, 0.074] s.
  - Per-request hit classes: A2 to A4 have 140/170, 82/90, 43/45 tier hits and 0 misses; A0 and A1 recompute every resumed turn that is not a GPU hit.
- Outputs compared with A0 (temperature 0, differing answers / compared). Noise floor first: A1, which only has GPU prefix hits, differs from A0 in turn 1 in 20/170, 3/90, 3/45 sessions and on the resumed turn in 19/170, 7/90, 2/45.
  - A2: turn 1 20/170, 3/90, 3/45; resumed 20/170, 3/90, 2/45 (at the noise floor).
  - A3: turn 1 17/170, 4/90, 2/45; **resumed 137/170, 79/90, 41/45**.
  - A4: turn 1 17/170, 5/90, 2/45; **resumed 137/170, 79/90, 41/45**.
  - The turn-1 differences between arms that cache nothing at that point show that temperature-0 answers are not bit-stable across server starts and batch shapes in this setup; the LMCache resumed-turn mismatch rate is far above it.

### Phase 3: cross-tenant timing (2026-12-05)

- New `benchmark/tenant_timing.py` (+ `benchmark/tests/test_tenant_timing.py`); `scripts/kv-offload/run-arm.sh` runs it with `RUNNER=tenant_timing OUT=results/kv-offload/security`. Per pair: tenant A sends a unique 2,048-token prompt P; for the "tier" cases unique filler prompts totalling 1.5x the GPU cache follow (so only a CPU/disk tier can still hold P); tenant B sends P (shared), then a fresh prompt of the same length (control); tenant A sends P again (positive control). 20 pairs per case, cases no salt / salt (A and B use different `cache_salt` values) x GPU-resident / tier-only, `max_tokens` 1, hits judged from the by-source counters (at least half the prompt tokens), full TTFTs saved. Arms: A1 (no tier, baseline), A2, A3. Nothing is read back and no prompt is reconstructed.
- A1 and A2 ran with `max_tokens` 1. **A3 failed on its first shared request** (`stream contained no generated content`): the server log shows a full LMCache hit (`LMCache hit tokens: 2048`, `Inference Engine computed tokens: 2032`, `need to load: 15`) and the response carried no text, consistent with the LMCache output problem found earlier (a one-token answer that decodes to nothing). Log kept in `results/kv-offload/security/a3-failed-max1/`. Fix: `--max-tokens` option (recorded in the result settings); A3 is rerun with 8, A1 and A2 stay with 1. Hit and miss are read from the counters, not from the text, so the difference does not change what is measured, but it is a difference between arms.
- The A3 rerun with `--max-tokens 8` failed the same way: a full LMCache hit returns a stream with no text at all (second failed attempt, `results/kv-offload/security/a3-failed-max8/`). So the empty answer is not a one-token artefact: after the load the model ends the answer immediately. Fix: `consume_session_stream` now also returns `first_event_seconds` (additive; one expectation in `test_session_bench.py` updated), and `tenant_timing.py` uses it as the TTFT of a request whose answer is empty and flags it (`empty_answer`, counted per case as `empty_answers`). A3 is run a third time with this; A1 and A2 (which never returned an empty answer) keep their results.
- **A3 third attempt succeeded** (`results/kv-offload/security/a3/`, `--max-tokens 8`, empty answers flagged). Results, 20 pairs each, 2,048-token prompts, tenant B with its own `cache_salt` where "salt" is on:
  - no salt, GPU: B hit 20/20, TTFT p50 0.026 s vs fresh 0.369 s.
  - salt on, GPU-resident: **B hit 20/20 as `tier_hit`** (0.025 s vs 0.372 s); tenant A's own repeat is a GPU hit.
  - no salt, tier only: 20/20 tier hits (0.025 s vs 0.371 s).
  - salt on, tier only: **20/20 tier hits** (0.022 s vs 0.365 s).
  - So the LMCache tier does not honour `cache_salt`: vLLM's own GPU prefix cache separates the tenants (B misses on the GPU), but LMCache serves B from the tier, because it keys chunks by token ids and not by the salted block hashes. In the native offload arm A2 the salt was honoured in all four cases (0/20 cross-tenant hits with salt on, A's own repeat hit).
  - Empty answers after LMCache loads: 9 of 60 requests in the no-salt GPU case, 1 in the salt GPU case, none in the tier cases (flagged `empty_answer`); these are part of the LMCache output problem.

### Phase 3: storage facts for the LMCache disk tier (2026-12-05)

- Before this check the disk folder `~/kv-offload-disk` held 585 files (about 8.6 GB) from the A4 full run, all owned by root with mode `-rw-r--r--` (world-readable), 14,680,064 B each (one 256-token chunk); names contain the model snapshot path and a hash of the chunk. New script `scripts/kv-offload/storage_facts.py`: records metadata only, looks for encryption/auth keys in the LMCache config, empties the folder with a throwaway container, starts A4, sends one 2,048-token prompt, stops the server, starts it again and sends the same prompt to see whether the files from the first process are used. No prompt is read back from the files.
- Storage facts, from `results/kv-offload/security/storage-facts.json` (A4, one 2,048-token prompt):
  - Folder `~/kv-offload-disk`: `drwxr-xr-x`, owner is the lab user (uid 1000); the files inside are owned by root (uid 0), mode `-rw-r--r--` (readable by every local user), each exactly 14,680,064 B (one 256-token chunk = 256 x 57,344 B); names contain the model snapshot path, a hash and `@half.pt`; the first four bytes of the files are not a zip header (`aac4c43d`), format not identified further and no content was read.
  - LMCache config (0.5.6): no key whose name mentions encryption, cipher, security, auth, TLS or a key (`lmcache_config_keys_mentioning_encryption_or_auth: []`). Nothing was found to encrypt the files; I did not check whether any exist outside the config.
  - Files are written straight away, not only at eviction: 8 files (2,048 tokens / 256) existed after the first request, with the 0.5 GiB CPU buffer far from full.
  - They persist after the request and after the server stops (8 files after `compose stop`).
  - They are not reused after a restart: the same prompt after the second start had 0 external-transfer tokens (`vllm:prompt_tokens_by_source` external 0, local compute 2,048) and the folder grew from 8 to 16 files. Likely cause: LMCache warned `PYTHONHASHSEED` is unset, so chunk hashes differ between processes; not tested with the variable set. The "LMCache hit tokens" list in the script output is cumulative over the reused container's log and is not used.
  - Cleanup: the files stay until removed; they can only be removed by root or, as done here, with a throwaway container that mounts the folder.

### Write-up (2026-12-05)

- `scripts/render-results.py`: three new generated tables (`kv-offload`, `kv-offload-security`, `kv-offload-breakeven`), all computed from `results/kv-offload/`; test added in `benchmark/tests/test_render.py`. README section "Resumed sessions and KV-cache tiers", report section 4.8 and the "Measured and not measured" row, repo-map row, intro lines, Limitations and "What I did not do" entries, Makefile targets (`kv-offload-preflight`, `kv-offload-arm`, `kv-offload-security`, `kv-offload-manifest`, new only).
- `scripts/kv-offload/make-manifest.py` wrote `results/kv-offload/manifest.json` (versions, flags and LMCache environment per arm, seeds, tier sizes, checksums of the result files).
- Caveats written into the README and report: A3/A4 answers differ from A0; A4 is not a cold-disk measurement (page cache not droppable without sudo); the B-vs-A salt result for LMCache is from 20 pairs of one length.

### Cleanup (2026-12-05)

- k3s `llm-inference/vllm` scaled back to 1; `kubectl rollout status` reported it successfully rolled out (Ready).
- `~/kv-offload-disk` emptied with a throwaway container (no sudo); the empty folder remains (it is a plain directory in the home folder, remove it with `rmdir` if not wanted). Arm containers `llm-lab-kvoff-*` removed; Docker volume `self-hosted-llm-lab_kv-disk` removed.
- Still on the machine from this experiment: the folder `~/kv-offload-disk` (empty) and the image layers of the pinned vLLM image (already used by the lab). Older leftovers are unchanged: Docker volumes `lab-cold-empty-cache` and `lab-cold-empty-cache-2`, the tenant PVCs, the Slurm services and the Apptainer files.

### LMCache diagnosis, round 2: research and multi-process mode (2026-12-05, after "do items in order")

- Source read in the image (LMCache 0.5.6): `lmcache/integration/vllm/vllm_v1_adapter.py` (the in-process connector used by A3, A3n and A4) contains **no mention of `salt`**; `lmcache_mp_connector.py` passes `cache_salts` on store and retrieve; the CLI has `lmcache quota` ("per-salt cache quotas") and the server has `--eviction-policy` and L2 adapters (`--l2-adapter '{"type":"fs","base_path":...}'`). This is a source-level reason why the in-process tier ignored `cache_salt` (A3: 20/20 cross-tenant hits), not yet shown to be the only one.
- Web search (standard) found nothing about garbled output after a load with the fused K/V layout; docs (docs.lmcache.ai MP quickstart/configuration, docs.vllm.ai LMCache example) give the MP commands. The vLLM page is built from the 0.34 tree, the LMCache compatibility page lists no pair with vLLM 0.32 and LMCache 0.5.6, and says no single validated pair exists. NVIDIA Dynamo's docs mention failures of the MP path on vLLM >= 0.20 without an LMCache fix, which may or may not apply to 0.5.6.
- k3s `llm-inference/vllm` scaled to 0 again for this GPU round (to be scaled back at the end).
- New diagnostic profile `m1`: `lmcache server --host localhost --port 5555 --l1-size-gb 3 --eviction-policy LRU` and vLLM in one container, `LMCacheMPConnector` with `kv_connector_module_path` as documented for vLLM >= 0.20, `--disable-hybrid-kv-cache-manager` (the MP connector requires it), GPU prefix caching off.
- **m1 (LMCache multi-process mode) failed on this machine.** vLLM registered its 28 KV tensors ("Wrapping 28 KV cache tensors for IPC", engine KV format `NL_X_NB_BS_NH_CS`), then `lmcache server` crashed in `ipc_wrapper.to_tensor()` -> `torch.UntypedStorage._new_shared_cuda` with `torch.AcceleratorError: CUDA error: invalid resource handle`; vLLM then waited and never became healthy (stopped by hand after about 6 minutes). The MP mode shares GPU memory between the two processes through CUDA IPC; I did not test whether WSL2 supports CUDA IPC in isolation, so "WSL2 lacks it" is the likely, not the proven, cause. I did not try `--isolated-ipc` or `--supported-transfer-mode` (not enough documentation to choose without guessing). Logs: `results/kv-offload/smoke4/m1/`. So the multi-process connector's salt handling could not be tested here either.
- **d5 (A3n + `LMCACHE_SAVE_DECODE_CACHE=True` + `PYTHONHASHSEED=0`)**: L=4096, 1 run, seed 1000: turn-1 answers differ from A1 in 0 of 9, resumed answers in 9 of 9. No change, so no need to split the two settings. Data: `results/kv-offload/smoke4/d5/`. Diagnosis summary: async scheduling off, chunk size 16, layerwise mode, Triton attention backend, decode-cache saving with a fixed hash seed and the multi-process mode were all tried; none removed the output mismatch (layerwise and multi-process mode did not start). Cause still unknown.

### Item 3: cold-disk A4 (2026-12-05)

- Page-cache drop without root: `posix_fadvise(DONTNEED)` after `os.sync()` on a file the user can open for reading. Check on a 1 GiB probe file in `~/kv-offload-disk` (removed afterwards): read 6.5 and 5.2 GB/s warm, 2.0 GB/s right after the drop, 4.95 GB/s warm again, so the call works here and the cold rate matches the earlier `dd` test (2.2 GB/s). New `scripts/kv-offload/drop-page-cache.py` and a `--before-resume-cmd` option of `session_bench run` (recorded in the result settings) run it between turn 1 and the resumed turns.
- Run: `OUT=results/kv-offload/cold scripts/kv-offload/run-arm.sh a4 --runs 5 --lengths 1024 2048 4096 --seed 1000 --before-resume-cmd "python3 scripts/kv-offload/drop-page-cache.py"`, same seeds as the main A4 run. The 0.5 GiB LMCache CPU buffer can still serve the most recent chunks; hit classes show how much came from the tier.
- **Cold-page-cache A4 result** (`results/kv-offload/cold/a4/`, 5 runs, same seeds): resumed-turn TTFT p50 0.049 [0.048, 0.050], 0.066 [0.066, 0.067], 0.113 [0.069, 0.158] s at L = 1,024 / 2,048 / 4,096, against the warm A4 run 0.044, 0.069, 0.063 s and recompute 0.196, 0.369, 0.732 s; tier hits 140/170, 82/90, 43/45 as before. So the warm A4 run flattered the disk tier only at 4,096 tokens, and cold A4 is still 4.0 to 6.5 times faster than recomputing. Answers of this run are as wrong as the main A4 run (same LMCache problem). README and report now have a generated `kv-offload-cold` table and no longer say that no cold number exists; the manifest lists this run.

### Item 4: more cross-tenant runs (2026-12-05)

- Extra runs of `benchmark/tenant_timing.py` into `results/kv-offload/security/extra/` (not read by the generated tables): L=1,024 and L=4,096 for A1, A2 and A3 with `--max-tokens 8` (20 pairs per case), and L=2,048 for A1 and A2 with `--max-tokens 8` (so the arms no longer differ in max_tokens). Built-in offload shared-memory permissions are checked separately.
- Extra cross-tenant runs finished (all 8 server starts, no failures): `results/kv-offload/security/extra/L1024/`, `L4096/` (A1, A2, A3) and `L2048-max8/` (A1, A2), `--max-tokens 8`, 20 pairs per case. Same result as the main table at every length: no salt, B hit A's prompt in 20/20 pairs wherever the prompt could still be (A1 only in the GPU cache; A2 and A3 also from the tier, A2 tier-only shared TTFT 0.024, 0.045, 0.066 s at 1,024, 2,048, 4,096 vs about 0.24, 0.54, 1.12 s for a new prompt); with a salt, 0/20 on A1 and A2 and 20/20 on A3 (A3 at L=1,024: 3 empty answers in the salt/GPU case). max_tokens 8 on A1 and A2 gave the same hit counts as max_tokens 1.
- A2 shared memory: started A2, `docker exec` listing: `/dev/shm` is a 4 GiB tmpfs (`rw,nosuid,nodev,noexec`) containing only `sem.mp-8bkulooy` (32 B, `-rw-------`, root); container `IpcMode=private`, not privileged; vLLM and the engine run as root. No KV files are visible there, so the 3 GiB tier lives in process memory (inferred); not read out of the process. Container removed afterwards.

### Cleanup after items 1 to 4 (2026-12-05)

- Arm containers `llm-lab-kvoff-*` removed, `~/kv-offload-disk` emptied with a throwaway container, k3s `llm-inference/vllm` scaled back to 1 (rollout reported success). Item 5 (concurrent load, a full-size GPU cache, a model with another attention type) was not started: each is a new experiment and needs decisions (a new model would have to be downloaded; a full-size cache cannot be overflowed 2x in 6.9 GiB of free host RAM).

## 2026-12-05: documentation update

- Added `docs/architecture.md` (Mermaid diagrams: lab overview, repo layers, KV tier placement per arm, workload sequence, cross-tenant check, file roles, limits). Linked from the README intro and repo table; added a small data-flow diagram to the KV-cache section. No numbers added; no results touched.
- `make render-check test lint` passed.
- Fixed the section 3.3 diagram in `docs/architecture.md`: a `;` inside a sequence-diagram Note is a statement separator in Mermaid and broke rendering on GitHub; replaced by a comma.
