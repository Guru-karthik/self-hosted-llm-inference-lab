"""Cross-tenant timing check for the KV-cache tiers (own lab server, measurement only).

For each pair, tenant A sends a unique prompt P; tenant B then sends the SAME prompt P (shared) and
a fresh prompt of the same length (control). If B's shared request is much faster than B's control,
or the server's by-source counters show cached tokens for it, B benefited from A's cache.
Cases: salt off/on (cache_salt: tenant A uses one value, tenant B another) x where P can still be:
"gpu" (B asks right after A) or "tier" (unique filler prompts of 1.5x the GPU cache are sent in
between, so only a CPU/disk tier can still hold P). A third request, tenant A again with its own salt,
is the positive control: it shows that the cache works at all in that case. Nothing is read back
from a cache and no prompt is reconstructed.

    python -m benchmark.tenant_timing --arm a2 --base-url http://localhost:8010/v1 --model qwen2.5-7b-awq \
        --gpu-kv-tokens 18720
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from benchmark.bench import across_runs, median, nearest_rank_percentile
from benchmark.session_bench import (
    build_context,
    chat_once,
    fetch_sources,
    first_messages,
    hit_type,
    make_token_counter,
    source_delta,
)

SALTS = {"A": "tenant-a-salt", "B": "tenant-b-salt"}
CASES = [("nosalt", "gpu"), ("salt", "gpu"), ("nosalt", "tier"), ("salt", "tier")]
SEED = 9000


def filler_count(gpu_kv_tokens: int, length: int, factor: float = 1.5) -> int:
    """Unique filler prompts needed to push everything older than them out of the GPU cache."""
    return math.ceil(gpu_kv_tokens * factor / length) + 1


def classify(result: dict[str, Any], before: dict[str, float], after: dict[str, float]) -> dict[str, Any]:
    record = {"turn1_prompt_tokens": result["prompt_tokens"] or 0, "source_tokens": source_delta(before, after)}
    return {"ttft_seconds": result["ttft_seconds"], "prompt_tokens": result["prompt_tokens"],
            "source_tokens": record["source_tokens"], "hit_type": hit_type(record)}


def summarize_case(pairs: list[dict[str, Any]]) -> dict[str, Any]:
    def ttfts(key: str) -> list[float]:
        return [p[key]["ttft_seconds"] for p in pairs if p[key]["ttft_seconds"] is not None]

    def hits(key: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        for pair in pairs:
            counts[pair[key]["hit_type"]] = counts.get(pair[key]["hit_type"], 0) + 1
        return counts

    shared, fresh, again = ttfts("shared"), ttfts("fresh"), ttfts("same_tenant")
    leaked = sum(1 for p in pairs if p["shared"]["hit_type"] in ("tier_hit", "gpu_hit", "mixed_hit"))
    return {
        "pairs": len(pairs),
        "ttft_shared_p50": median(shared), "ttft_fresh_p50": median(fresh), "ttft_same_tenant_p50": median(again),
        "ttft_shared_p95": nearest_rank_percentile(shared, 0.95),
        "ttft_fresh_p95": nearest_rank_percentile(fresh, 0.95),
        "shared_faster_than_fresh_by_half": sum(
            1 for p in pairs if p["shared"]["ttft_seconds"] is not None and p["fresh"]["ttft_seconds"] is not None
            and p["shared"]["ttft_seconds"] < 0.5 * p["fresh"]["ttft_seconds"]),
        "cross_tenant_cache_hits": leaked,
        "empty_answers": sum(1 for p in pairs for k in ("shared", "fresh", "same_tenant") if p[k].get("empty_answer")),
        "shared_hit_types": hits("shared"), "fresh_hit_types": hits("fresh"), "same_tenant_hit_types": hits("same_tenant"),
    }


def run_case(args: argparse.Namespace, case_no: int, salt_mode: str, where: str,
             count_tokens: Callable[[str], int], server_root: str) -> dict[str, Any]:
    salt = (lambda who: SALTS[who]) if salt_mode == "salt" else (lambda who: None)
    fillers = filler_count(args.gpu_kv_tokens, args.length) if where == "tier" else 0
    pairs = []

    def send(messages: list[dict[str, str]], who: str) -> dict[str, Any]:
        before = fetch_sources(server_root)
        result = chat_once(args.base_url, args.model, messages, args.timeout, salt(who), max_tokens=args.max_tokens)
        after = fetch_sources(server_root)
        empty_answer = False
        if not result["success"] and result.get("first_event_seconds") is not None and result.get("prompt_tokens"):
            # The server answered but the text is empty (seen after LMCache loads): time to the first
            # stream event stands in for the first token, and the request is flagged.
            result["ttft_seconds"], empty_answer = result["first_event_seconds"], True
        elif not result["success"]:
            raise RuntimeError(f"request failed: {result['error']}")
        return {**classify(result, before, after), "empty_answer": empty_answer}

    for pair in range(args.pairs):
        unique = lambda role: build_context(SEED, case_no * 100000 + pair * 1000 + role, args.length, count_tokens)
        shared_prompt = first_messages(unique(0))
        send(shared_prompt, "A")
        for filler in range(fillers):
            chat_once(args.base_url, args.model, first_messages(unique(10 + filler)), args.timeout, None, max_tokens=1)
        shared = send(shared_prompt, "B")
        fresh = send(first_messages(unique(1)), "B")
        same_tenant = send(shared_prompt, "A")
        pairs.append({"pair": pair, "shared": shared, "fresh": fresh, "same_tenant": same_tenant})
        print(f"{salt_mode}/{where} pair {pair + 1}/{args.pairs}: shared {shared['ttft_seconds']:.3f}s "
              f"({shared['hit_type']}), fresh {fresh['ttft_seconds']:.3f}s, A again {same_tenant['ttft_seconds']:.3f}s "
              f"({same_tenant['hit_type']})", flush=True)
    return {"salt": salt_mode, "where_prompt_can_be": where, "fillers_between": fillers,
            "summary": summarize_case(pairs), "pairs": pairs}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arm", required=True)
    parser.add_argument("--base-url", default="http://localhost:8010/v1")
    parser.add_argument("--model", default="qwen2.5-7b-awq")
    parser.add_argument("--gpu-kv-tokens", type=int, required=True)
    parser.add_argument("--length", type=int, default=2048)
    parser.add_argument("--pairs", type=int, default=20)
    parser.add_argument("--max-tokens", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--output-dir", type=Path, default=Path("results/kv-offload/security"))
    args = parser.parse_args(argv)
    server_root = args.base_url.rsplit("/v1", 1)[0]
    count_tokens = make_token_counter(server_root, args.model)
    started = datetime.now(timezone.utc)
    cases = [run_case(args, number, salt_mode, where, count_tokens, server_root)
             for number, (salt_mode, where) in enumerate(CASES, start=1)]
    out_dir = args.output_dir / args.arm
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"tenant_timing_{started.strftime('%Y%m%dT%H%M%SZ')}.json"
    path.write_text(json.dumps({
        "arm": args.arm, "generated_at_utc": started.isoformat(), "base_url": args.base_url, "model": args.model,
        "settings": {"length": args.length, "pairs": args.pairs, "gpu_kv_tokens": args.gpu_kv_tokens,
                     "salts": "tenant A and tenant B use different fixed strings when salt is on", "max_tokens": args.max_tokens,
                     "seed": SEED}, "cases": cases}, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
