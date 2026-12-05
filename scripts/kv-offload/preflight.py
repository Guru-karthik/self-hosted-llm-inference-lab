#!/usr/bin/env python3
"""Preflight facts for the KV-cache tier experiment -> results/kv-offload/preflight.json.

Needs Docker running (no GPU is used by the containers started here) and no sudo.
    python3 scripts/kv-offload/preflight.py [--disk-dir ~/kv-offload-disk] [--server-log results/kv-offload/a1/server.log]
The server log (from run-arm.sh) lets it compare the GPU KV capacity vLLM logged with the
capacity computed from the model's config.json, and read whether prefix caching defaults on.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

IMAGE = "vllm/vllm-openai@sha256:befccf0e7e4089aa23926bb6f887a85c0d46c2a99e6de5c5ffdf5cb7957c5b34"
HF_VOLUME = "self-hosted-llm-lab_huggingface-cache"
KV_CACHE_BYTES = 1073741824
SLOW_FILESYSTEMS = {"9p", "v9fs", "drvfs", "fuseblk", "fuse", "virtiofs", "smb", "cifs"}
DD_TEST = ("dd if=/dev/zero of=/kv-disk/.speedtest bs=1M count=512 conv=fsync 2>&1 | tail -1; "
           "sync; dd if=/kv-disk/.speedtest of=/dev/null bs=1M 2>&1 | tail -1; rm -f /kv-disk/.speedtest")


def docker() -> list[str]:
    for name in ("docker", "docker.exe"):
        if shutil.which(name):
            return [name]
    sys.exit("Docker CLI not found; start Docker Desktop with WSL integration.")


def run(cmd: list[str], check: bool = True) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if check and result.returncode:
        sys.exit(f"{' '.join(cmd)} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout.strip()


def in_image(shell: str, *mounts: str) -> str:
    cmd = [*docker(), "run", "--rm", "--gpus", "all", "--entrypoint", "sh"]
    for mount in mounts:
        cmd += ["-v", mount]
    return run([*cmd, IMAGE, "-c", shell])


def meminfo() -> dict[str, int]:
    values = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
    return {key: int(values[key].split()[0]) // 1024 for key in ("MemTotal", "MemAvailable", "SwapTotal")}


def disk_probe(label: str, mount: str) -> dict:
    fs = in_image("stat -f -c %T /kv-disk", mount)
    speed = in_image(DD_TEST, mount).splitlines()
    return {"label": label, "mount": mount, "filesystem_seen_in_container": fs,
            "write_test": speed[0] if speed else None, "read_test": speed[1] if len(speed) > 1 else None,
            "native_looking": fs.lower() not in SLOW_FILESYSTEMS}


def model_kv(volume: str) -> dict:
    text = in_image("cat /root/.cache/huggingface/hub/models--Qwen--Qwen2.5-7B-Instruct-AWQ/snapshots/*/config.json",
                    f"{volume}:/root/.cache/huggingface:ro")
    config = json.loads(text)
    head_dim = config.get("head_dim") or config["hidden_size"] // config["num_attention_heads"]
    dtype_bytes = {"float16": 2, "bfloat16": 2, "float32": 4}[config["torch_dtype"]]
    per_token = 2 * config["num_hidden_layers"] * config["num_key_value_heads"] * head_dim * dtype_bytes
    return {"layers": config["num_hidden_layers"], "kv_heads": config["num_key_value_heads"], "head_dim": head_dim,
            "dtype": config["torch_dtype"], "bytes_per_token": per_token,
            "expected_tokens_for_kv_cache_bytes": KV_CACHE_BYTES / per_token,
            "kv_cache_memory_bytes": KV_CACHE_BYTES}


def from_log(path: Path | None, expected_tokens: float) -> dict:
    if path is None or not path.exists():
        return {"server_log": None}
    log = path.read_text(errors="replace")
    size = re.findall(r"GPU KV cache size: ([0-9,]+) tokens", log)
    prefix = re.findall(r"enable_prefix_caching=(True|False)", log)
    logged = int(size[-1].replace(",", "")) if size else None
    return {"server_log": str(path), "logged_gpu_kv_tokens": logged,
            "difference_from_expected_percent": None if logged is None else round(100 * (logged - expected_tokens) / expected_tokens, 3),
            "prefix_caching_in_engine_config": prefix[-1] if prefix else None}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disk-dir", type=Path, default=Path.home() / "kv-offload-disk")
    parser.add_argument("--server-log", type=Path)
    parser.add_argument("--output", type=Path, default=Path("results/kv-offload/preflight.json"))
    args = parser.parse_args()
    args.disk_dir.mkdir(parents=True, exist_ok=True)
    gpu = run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used,driver_version", "--format=csv,noheader"])
    help_text = in_image("vllm serve --help=all 2>/dev/null")
    flags = {flag: flag in help_text for flag in ("--kv-offloading-backend", "--kv-offloading-size", "--kv-transfer-config",
                                                    "--enable-prompt-tokens-details", "--kv-cache-memory-bytes")}
    probes = [disk_probe("bind mount on WSL disk", f"{args.disk_dir.resolve()}:/kv-disk"),
              disk_probe("Docker named volume", "self-hosted-llm-lab_kv-disk:/kv-disk")]
    chosen = next((p for p in probes if p["native_looking"]), None)
    lmcache = in_image("python3 -c \"import lmcache,vllm;print(vllm.__version__, lmcache.__version__)\" 2>/dev/null | tail -1")
    salt = in_image("grep -c cache_salt /usr/local/lib/python3.12/dist-packages/vllm/entrypoints/openai/chat_completion/protocol.py")
    kv = model_kv(HF_VOLUME)
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "gpu": gpu, "image": IMAGE, "vllm_and_lmcache_versions": lmcache,
        "help_flags_present": flags, "chat_request_has_cache_salt_field": int(salt) > 0,
        "memory_mib": meminfo(),
        "disk_candidates": probes,
        "disk_choice": chosen and {"label": chosen["label"], "KV_DISK_MOUNT": chosen["mount"].split(":")[0]},
        "disk_choice_note": None if chosen else "no candidate looks like a native filesystem; stop and ask",
        "model_kv": kv,
        **from_log(args.server_log, kv["expected_tokens_for_kv_cache_bytes"]),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
