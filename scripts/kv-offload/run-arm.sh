#!/usr/bin/env bash
# Start one KV-tier arm (a0..a4), wait until it serves, run benchmark/session_bench.py against it,
# save the server log and flags, and stop it. The k3s vLLM must be scaled to 0 first (one GPU).
#   scripts/kv-offload/run-arm.sh a1 [--runs 1 --lengths 1024 --sessions 6 ...]
# Needs .venv-mcp (or PY=...) with benchmark/requirements.txt. No sudo.
set -euo pipefail

arm="${1:?usage: $0 a0|a1|a2|a3|a3n|a4|d1|d2|d3|d4|d5|m1 [session_bench run options]}"
shift
case "$arm" in a0|a1|a2|a3|a3n|a4|d1|d2|d3|d4|d5|m1) ;; *) echo "unknown arm: $arm" >&2; exit 2 ;; esac

if command -v docker >/dev/null 2>&1; then docker_cmd=(docker)
elif command -v docker.exe >/dev/null 2>&1; then docker_cmd=(docker.exe)
else echo "Docker CLI unavailable; start Docker Desktop with WSL integration." >&2; exit 1; fi

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
compose=("${docker_cmd[@]}" compose -f "$repo/docker/compose.offload.yaml" --profile "$arm")
out="${OUT:-$repo/results/kv-offload}/$arm"
py="${PY:-$repo/.venv-mcp/bin/python}"
container="llm-lab-kvoff-$arm"
mkdir -p "$out"

# Disk tier location: the preflight's choice unless KV_DISK_MOUNT is set.
if [[ -z "${KV_DISK_MOUNT:-}" ]]; then
  KV_DISK_MOUNT="$(python3 -c "import json;print(json.load(open('$repo/results/kv-offload/preflight.json'))['disk_choice']['KV_DISK_MOUNT'])")"
fi
export KV_DISK_MOUNT

stop() { "${compose[@]}" stop "$arm" >/dev/null 2>&1 || true; }
trap stop EXIT

# Only one of our containers may hold the GPU.
for other in a0 a1 a2 a3 a3n a4 d1 d2 d3 d4 d5 m1; do
  [[ "$other" == "$arm" ]] || "${docker_cmd[@]}" compose -f "$repo/docker/compose.offload.yaml" \
    --profile "$other" stop "$other" >/dev/null 2>&1 || true
done

start=$(date +%s)
"${compose[@]}" up -d "$arm"
until curl -fs http://localhost:8010/health >/dev/null 2>&1; do
  if [[ -z "$("${docker_cmd[@]}" ps -q --filter "name=$container")" ]]; then
    "${docker_cmd[@]}" logs "$container" >"$out/server.log" 2>&1 || true
    echo "$container exited before it was healthy; log in $out/server.log" >&2; exit 1
  fi
  sleep 5
done
echo "$arm healthy after $(( $(date +%s) - start )) s"

"${docker_cmd[@]}" logs "$container" >"$out/server.log" 2>&1
capacity="$(grep -oE 'GPU KV cache size: [0-9,]+ tokens' "$out/server.log" | tail -1 | grep -oE '[0-9,]+' | tr -d ,)"
[[ -n "$capacity" ]] || { echo "no 'GPU KV cache size' line in the server log" >&2; exit 1; }
echo "GPU KV capacity: $capacity tokens"
"${docker_cmd[@]}" inspect "$container" >"$out/container-inspect.json"
echo "$(( $(date +%s) - start ))" >"$out/seconds_to_healthy.txt"
echo "$capacity" >"$out/gpu_kv_tokens.txt"

cd "$repo"
# RUNNER=tenant_timing runs the cross-tenant timing check (Phase 3) instead of the session benchmark.
if [[ "${RUNNER:-session_bench}" == "tenant_timing" ]]; then
  "$py" -m benchmark.tenant_timing --arm "$arm" --base-url http://localhost:8010/v1 \
    --model qwen2.5-7b-awq --gpu-kv-tokens "$capacity" --output-dir "${OUT:-$repo/results/kv-offload/security}" "$@"
else
  "$py" -m benchmark.session_bench run --arm "$arm" --base-url http://localhost:8010/v1 \
    --model qwen2.5-7b-awq --gpu-kv-tokens "$capacity" --output-dir "${OUT:-$repo/results/kv-offload}" "$@"
fi
"${docker_cmd[@]}" logs "$container" >"$out/server.log" 2>&1
curl -fs http://localhost:8010/metrics >"$out/metrics-after.txt" || true
