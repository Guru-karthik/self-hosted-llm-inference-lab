#!/usr/bin/env python3
"""Phase 3, storage facts for the LMCache disk tier (arm A4). Measurement only: it never reads a
prompt back out of the files, it only looks at metadata (owner, mode, size, name, first bytes of the
container format), at the config keys LMCache offers, and at whether a restarted server serves a
previous request from the files.

    .venv-mcp/bin/python scripts/kv-offload/storage_facts.py   # k3s vLLM must be scaled to 0
Writes results/kv-offload/security/storage-facts.json. Uses a throwaway container, not sudo, to empty the folder.
"""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from benchmark.session_bench import build_context, chat_once, fetch_sources, first_messages, make_token_counter, source_delta  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
COMPOSE = ["docker", "compose", "-f", str(REPO / "docker/compose.offload.yaml"), "--profile", "a4"]
IMAGE = "vllm/vllm-openai@sha256:befccf0e7e4089aa23926bb6f887a85c0d46c2a99e6de5c5ffdf5cb7957c5b34"
ROOT = "http://localhost:8010"
MODEL = "qwen2.5-7b-awq"
DISK = Path(json.load(open(REPO / "results/kv-offload/preflight.json"))["disk_choice"]["KV_DISK_MOUNT"])
ENV = {**os.environ, "KV_DISK_MOUNT": str(DISK)}


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, env=ENV, text=True, capture_output=True, **kw)


def wait_healthy(limit: int = 900) -> float:
    start = time.time()
    while time.time() - start < limit:
        if run(["curl", "-fs", f"{ROOT}/health"]).returncode == 0:
            return time.time() - start
        time.sleep(3)
    raise SystemExit("server did not become healthy")


def files() -> list[Path]:
    return sorted(p for p in DISK.iterdir() if p.is_file())


def snapshot() -> dict:
    fs = files()
    modes = sorted({stat.filemode(p.stat().st_mode) for p in fs})
    owners = sorted({p.stat().st_uid for p in fs})
    sizes = sorted({p.stat().st_size for p in fs})
    return {"files": len(fs), "total_bytes": sum(p.stat().st_size for p in fs), "modes": modes, "owner_uids": owners,
            "distinct_file_sizes": sizes[:5],
            "first_bytes_hex": fs[0].read_bytes()[:4].hex() if fs else None,
            "example_name_pattern": re.sub(r"[0-9a-f]{12,}", "<hash>", fs[0].name)[-60:] if fs else None}


def log_hit_tokens() -> list[str]:
    log = run(["docker", "logs", "llm-lab-kvoff-a4"]).stdout + run(["docker", "logs", "llm-lab-kvoff-a4"]).stderr
    return re.findall(r"LMCache hit tokens: (\d+)", log)


def main() -> int:
    facts = {"generated_at_utc": datetime.now(timezone.utc).isoformat(), "disk_path": str(DISK)}
    facts["folder"] = {"mode": stat.filemode(DISK.stat().st_mode), "owner_uid": DISK.stat().st_uid, "my_uid": os.getuid()}
    facts["before_restart_test_existing_files"] = snapshot()
    cfg = run(["docker", "run", "--rm", "--gpus", "all", "--entrypoint", "python3", IMAGE, "-c",
               "import inspect,re;from lmcache.v1 import config;s=inspect.getsource(config);"
               "print([k for k in re.findall(r'\"([a-z_]+)\":\\s*\\{\\s*\"type\"', s) if re.search('crypt|secur|cipher|encr|key|auth|tls', k)])"]).stdout
    facts["lmcache_config_keys_mentioning_encryption_or_auth"] = cfg.strip().splitlines()[-1]
    # Empty the folder with a throwaway container (the files belong to root), then start A4.
    run(["docker", "run", "--rm", "-v", f"{DISK}:/d", "--entrypoint", "sh", IMAGE, "-c", "find /d -mindepth 1 -delete"])
    assert not files(), "folder not empty"
    run(["docker", "compose", "-f", str(REPO / "docker/compose.offload.yaml"), "stop"])
    run([*COMPOSE, "up", "-d", "a4"])
    facts["first_start_seconds"] = round(wait_healthy())
    count = make_token_counter(ROOT, MODEL)
    prompt = first_messages(build_context(7777, 1, 2048, count))
    before = fetch_sources(ROOT)
    first = chat_once(f"{ROOT}/v1", MODEL, prompt, 300, max_tokens=8)
    time.sleep(5)
    facts["after_first_request"] = {**snapshot(), "request_ttft_s": first["ttft_seconds"], "sources": source_delta(before, fetch_sources(ROOT))}
    # Is a file written for every chunk straight away, or only when the CPU buffer evicts? 2,048 tokens = 8 chunks of 256.
    run([*COMPOSE, "stop", "a4"])
    facts["after_server_stop"] = snapshot()
    run([*COMPOSE, "up", "-d", "a4"])
    facts["second_start_seconds"] = round(wait_healthy())
    before = fetch_sources(ROOT)
    second = chat_once(f"{ROOT}/v1", MODEL, prompt, 300, max_tokens=8)
    facts["after_restart_same_prompt"] = {"request_ttft_s": second["ttft_seconds"], "empty_answer": not second["success"],
                                          "sources": source_delta(before, fetch_sources(ROOT)),
                                          "lmcache_hit_tokens_in_log": log_hit_tokens()}
    facts["after_restart_files"] = snapshot()
    run([*COMPOSE, "stop", "a4"])
    out = REPO / "results/kv-offload/security/storage-facts.json"
    out.write_text(json.dumps(facts, indent=2) + "\n")
    print(json.dumps(facts, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
