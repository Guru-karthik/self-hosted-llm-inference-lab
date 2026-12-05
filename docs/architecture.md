# Architecture

How the lab is put together, and how the KV-cache tier experiment (the newest part) works. Every number quoted here comes from `results/` or [`LOG.md`](../LOG.md); the tables are generated in the [README](../README.md) and the [report](report.md).

## 1. The lab at a glance

One machine: a Windows host with one 16 GB GPU, WSL2 Ubuntu, Docker Desktop and a single-node k3s. Only one thing uses the GPU at a time unless an experiment says otherwise (time-slicing is used for the two-tenant test only).

```mermaid
flowchart TB
  subgraph hw["Windows host: RTX 5070 Ti 16 GB"]
    subgraph wsl["WSL2 Ubuntu 24.04 (15 GiB RAM seen)"]
      subgraph dock["Docker (Compose, one engine at a time)"]
        CMP["Engine comparison<br/>Ollama vs vLLM"]
        OFF["KV-tier arms A0 to A4<br/>docker/compose.offload.yaml"]
      end
      subgraph kube["k3s, single node"]
        INF["ns llm-inference<br/>vLLM, PVCs, model-fetch Job"]
        TEN["ns tenant-a / tenant-b<br/>quota, RBAC, NetworkPolicy"]
        MON["ns monitoring<br/>Prometheus, Grafana, DCGM"]
      end
      SLM["Slurm sandbox<br/>benchmark job arrays"]
      OPS["mcp/ server + agent + eval<br/>read-only tools"]
    end
  end
  BEN["benchmark/<br/>bench.py, session_bench.py,<br/>tenant_timing.py"]
  BEN --> CMP
  BEN --> INF
  BEN --> OFF
  SLM --> BEN
  MON --> INF
  MON --> TEN
  OPS --> MON
  OPS --> INF
```

The GPU is the shared constraint. The k3s vLLM Deployment is scaled to 0 before a Docker experiment uses the GPU and scaled back to 1 afterwards; each experiment's `LOG.md` entry records this.

## 2. Repo layers

```mermaid
flowchart LR
  subgraph def["Definition"]
    DC["docker/*.yaml"]
    K8["k8s/**"]
    SC["scripts/**"]
  end
  subgraph run["Measurement"]
    BM["benchmark/*.py"]
    MC["mcp/**"]
  end
  subgraph out["Evidence"]
    RS["results/**<br/>raw JSON / CSV"]
    LG["LOG.md<br/>commands, problems"]
  end
  subgraph doc["Write-up"]
    RR["scripts/render-results.py"]
    RD["README.md, docs/report.md"]
  end
  def --> run --> RS
  run --> LG
  RS --> RR --> RD
  RR -. "CI: --check" .-> RD
```

Rule enforced by CI: the benchmark tables in the README and report are generated from `results/` between `BEGIN/END generated` markers, and `make render-check` fails if they drift from the files.

## 3. KV-cache tier experiment

**Question:** after a chat session's KV cache has been pushed out of GPU memory, is it faster to load it back from host RAM or local disk than to recompute the whole prompt?

### 3.1 Where the KV cache can live

```mermaid
flowchart LR
  subgraph gpu["GPU (fixed 1 GiB KV cache = 18,720 tokens)"]
    G["GPU prefix cache<br/>(A1 and up)"]
  end
  subgraph ram["Host RAM"]
    R2["A2: vLLM native offload, 3 GiB"]
    R3["A3: LMCache CPU, 3 GiB"]
    R4["A4: LMCache CPU buffer, 0.5 GiB"]
  end
  subgraph disk["Local disk (WSL ext4)"]
    D["A4: LMCache files, 8 GiB<br/>~/kv-offload-disk"]
  end
  G -- "evict (oldest sessions)" --> R2
  G -- "evict" --> R3
  G -- "evict" --> R4
  R4 -- "spill" --> D
  R2 -- "hit: load back" --> G
  R3 -- "hit: load back" --> G
  D -- "hit: load back" --> R4
  A0["A0: no prefix cache<br/>always recompute"] ~~~ G
```

| Arm | What it is | Connector |
|---|---|---|
| A0 | prefix caching off (always recompute) | none |
| A1 | GPU prefix cache only | none |
| A2 | vLLM built-in CPU offload, 3 GiB | `--kv-offloading-backend native` |
| A3 | LMCache, CPU RAM 3 GiB | `LMCacheConnectorV1` (in process) |
| A4 | LMCache, 0.5 GiB CPU + 8 GiB disk | `LMCacheConnectorV1`, `file:///kv-disk/` |

The small GPU cache is deliberate: about 6.9 GiB of host RAM was free, which could not hold twice a default-size cache. The result describes behaviour once the cache is exceeded, not a full-size card.

### 3.2 One run of the workload

```mermaid
sequenceDiagram
  participant W as session_bench.py
  participant V as vLLM server (one arm)
  participant T as tier (RAM / disk)
  Note over W,V: S unique seeded sessions of L tokens,<br/>S x L about 2x the GPU cache
  loop every session
    W->>V: turn 1 (context + 64 token answer)
    V->>T: save KV blocks (A2 to A4)
  end
  opt A4 cold run only
    W->>W: drop page cache of the disk folder
  end
  loop random order, one at a time
    W->>V: GET /metrics (before)
    W->>V: turn 2 (same history + follow-up)
    V-->>T: look up blocks (A2 to A4)
    T-->>V: load into GPU
    V-->>W: first token (TTFT) + answer
    W->>V: GET /metrics (after)
    Note over W: tier hit = rise of external_kv_transfer<br/>prompt tokens, not speed
  end
```

Per-source prompt-token counters (`local_compute`, `local_cache_hit`, `external_kv_transfer`) classify each resumed turn. Five runs per arm and length with the same seeds in every arm; fresh server start per arm; temperature 0. Answers are compared with A0 and the noise floor comes from A1 and from turn 1.

### 3.3 Cross-tenant timing check

```mermaid
sequenceDiagram
  participant A as tenant A
  participant B as tenant B
  participant V as vLLM + tier
  A->>V: prompt P (salt A or none)
  opt tier-only case
    A->>V: unique filler of 1.5x GPU cache (flushes P from GPU)
  end
  B->>V: same prompt P (salt B or none)
  B->>V: control: new prompt, same length
  Note over A,V: hit = TTFT about 0.02 s vs 0.35 to 0.5 s miss,<br/>20 pairs per case, counters confirm the source
```

Findings, in one line each: without a salt every arm that holds the prompt leaks a timing signal; `cache_salt` works on the GPU and in the built-in A2 tier; LMCache's in-process connector ignored it (its adapter has no salt handling). Details and the storage facts are in the README section and [report 4.8](report.md).

### 3.4 Files

| File | Role |
|---|---|
| `benchmark/session_bench.py` | resumed-session workload, `run` and `compare` |
| `benchmark/tenant_timing.py` | cross-tenant timing check |
| `docker/compose.offload.yaml` | one profile per arm plus diagnostic profiles (d1 to d5, m1, a3n) |
| `scripts/kv-offload/run-arm.sh` | starts an arm, runs the workload, saves results |
| `scripts/kv-offload/preflight.sh` | GPU, memory, filesystem and KV-size facts |
| `scripts/kv-offload/storage_facts.py` | disk tier owner, mode, size, restart persistence |
| `scripts/kv-offload/drop-page-cache.py` | cold-disk run, no root (`posix_fadvise`) |
| `scripts/kv-offload/make-manifest.py` | versions, flags, seeds, checksums |
| `results/kv-offload/` | all raw results, including failed attempts and diagnostics |

## 4. Known limits of the design

- One machine, WSL2 storage, synthetic text, one dense-attention model, short answers, one request at a time (no load, no queueing).
- LMCache arms (A3, A4) returned different answers from A0; the cause was not found, so their speed is not comparable like for like.
- LMCache multi-process mode did not start here (CUDA IPC "invalid resource handle", probably WSL2).
- Not an implementation of any published tiered KV store.
