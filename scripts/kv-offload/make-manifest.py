#!/usr/bin/env python3
"""Write results/kv-offload/manifest.json: versions, flags, seeds, tier sizes and a checksum of every
result file of the KV-tier experiment, taken from the files themselves (preflight, container inspect, result JSON)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KV = ROOT / "results" / "kv-offload"
ARMS = ["a0", "a1", "a2", "a3", "a4"]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    pre = json.loads((KV / "preflight.json").read_text())
    arms = {}
    for arm in ARMS:
        session = next((KV / arm).glob("session_*.json"))
        data = json.loads(session.read_text())
        inspect = json.loads((KV / arm / "container-inspect.json").read_text())[0]
        env = [e for e in inspect["Config"]["Env"] if e.startswith("LMCACHE_")]
        arms[arm] = {
            "result_file": str(session.relative_to(ROOT)), "sha256": sha(session),
            "server_flags": inspect["Config"]["Cmd"], "lmcache_environment": env,
            "gpu_kv_tokens": int((KV / arm / "gpu_kv_tokens.txt").read_text()),
            "seconds_to_healthy": int((KV / arm / "seconds_to_healthy.txt").read_text()),
            "peak_vram_mib": data["peak_vram_mib"], "settings": data["settings"],
            "sessions_per_run": {str(l["length"]): l["sessions_per_run"] for l in data["levels"]},
            "started_utc": data["generated_at_utc"],
        }
    security = {str(p.relative_to(ROOT)): sha(p) for p in sorted((KV / "security").rglob("*.json"))
                if "inspect" not in p.name}
    manifest = {
        "experiment": "Do KV-cache tiers (host RAM, local disk) make resumed multi-turn sessions faster than recomputing them?",
        "note": "A scaled-down relative of a tiered KV store idea; not an implementation of one.",
        "image": pre["image"], "versions": pre["vllm_and_lmcache_versions"], "gpu": pre["gpu"],
        "model": "Qwen/Qwen2.5-7B-Instruct-AWQ", "kv_bytes_per_token": pre["model_kv"]["bytes_per_token"],
        "fixed_gpu_kv_cache_bytes": pre["model_kv"]["kv_cache_memory_bytes"],
        "disk_tier_path": pre["disk_choice"]["KV_DISK_MOUNT"], "seeds": "seed 1000 + run number 1 to 5, identical in every arm",
        "tier_sizes": {"a2": "3 GiB (--kv-offloading-size 3)", "a3": "3 GiB (LMCACHE_MAX_LOCAL_CPU_SIZE)",
                       "a4": "0.5 GiB CPU buffer + 8 GiB disk (LMCACHE_MAX_LOCAL_DISK_SIZE)"},
        "arms": arms, "a4_cold_page_cache_run": {"result_file": str(next((KV / "cold" / "a4").glob("session_*.json")).relative_to(ROOT)),
                                                  "sha256": sha(next((KV / "cold" / "a4").glob("session_*.json"))),
                                                  "page_cache_drop": "scripts/kv-offload/drop-page-cache.py between turn 1 and the resumed turns"},
        "security_files_sha256": security,
        "diagnostic_files": "results/kv-offload/smoke*/ (smoke runs and LMCache diagnosis d1 to d4; not part of any table)",
        "storage_facts": "results/kv-offload/security/storage-facts.json",
    }
    (KV / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print("wrote", KV / "manifest.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
