#!/usr/bin/env python3
"""Resumed-session benchmark for a KV-cache tier experiment (vLLM, OpenAI-compatible API).

Question: after a session's KV cache has been pushed out of GPU memory, is resuming it faster
when the cache was kept in host RAM or on local disk than when it has to be recomputed?

Per run: S sessions with unique synthetic contexts of L tokens. Turn 1 builds each context.
Because S is chosen so the total cached tokens exceed 2x the GPU KV capacity, earlier sessions
no longer fit in GPU memory. Turn 2 resumes the sessions one at a time in a seeded random
order. Cache hits are read from the server's own counters (vllm:prompt_tokens_by_source), not
inferred from timing.

This is a small measurement script, not an implementation of any published system.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

import requests

from benchmark.bench import (
    GpuMemorySampler,
    across_runs,
    gpu_info,
    median,
    nearest_rank_percentile,
    parse_sse_data,
)

SOURCES = ("local_compute", "local_cache_hit", "external_kv_transfer")
SOURCE_METRIC = "vllm:prompt_tokens_by_source_total"
FOLLOW_UP_1 = "Summarise the passage above in one sentence."
FOLLOW_UP_2 = "Now say in one sentence what you would check first."
OUTPUT_TOKENS = 64
SYLLABLES = ["ba", "ke", "lo", "mi", "ra", "su", "ti", "vo", "ne", "da", "fi", "gu", "he", "jo", "ku", "pa"]
FILLER = " the"
ACROSS = ["ttft_p50_seconds", "e2e_p50_seconds", "tier_hit_share", "gpu_hit_share", "recomputed_share"]


# ---------------------------------------------------------------- context building

def build_context(seed: int, session: int, target_tokens: int,
                  count_tokens: Callable[[str], int], tolerance: int = 0) -> str:
    """Deterministic, unique text whose prompt is exactly target_tokens long.

    count_tokens(text) must return the number of prompt tokens the server counts for a
    request carrying that text. The text is built from seeded pseudo-words, resized by
    whole words, then padded one common word at a time to hit the target.
    """
    rng = random.Random(f"{seed}:{session}")

    def word() -> str:
        return "".join(rng.choice(SYLLABLES) for _ in range(rng.randint(2, 4)))

    words = [word() for _ in range(max(8, target_tokens // 3))]
    for _ in range(20):
        count = count_tokens(" ".join(words))
        if abs(count - target_tokens) <= max(tolerance, 8):
            break
        per_word = count / len(words)
        wanted = max(8, round(len(words) + (target_tokens - count) / per_word))
        if wanted > len(words):
            words += [word() for _ in range(wanted - len(words))]
        else:
            words = words[:wanted]
    text = " ".join(words)
    count = count_tokens(text)
    while count > target_tokens + tolerance and len(words) > 8:
        words.pop()
        text = " ".join(words)
        count = count_tokens(text)
    pads = 0
    while count < target_tokens - tolerance and pads < 64:
        text += FILLER
        pads += 1
        count = count_tokens(text)
    return text


def first_messages(context: str) -> list[dict[str, str]]:
    return [{"role": "user", "content": f"{context}\n\n{FOLLOW_UP_1}"}]


def resume_messages(first: list[dict[str, str]], answer: str) -> list[dict[str, str]]:
    return first + [{"role": "assistant", "content": answer}, {"role": "user", "content": FOLLOW_UP_2}]


def session_count(gpu_kv_tokens: int, tokens_per_session: int, factor: float = 2.0, minimum: int = 4) -> int:
    """Smallest number of sessions whose total cached tokens exceed factor x GPU capacity."""
    if gpu_kv_tokens <= 0 or tokens_per_session <= 0:
        raise ValueError("capacity and session size must be positive")
    return max(minimum, math.floor(factor * gpu_kv_tokens / tokens_per_session) + 1)


# ---------------------------------------------------------------- metrics and streams

def parse_source_tokens(metrics_text: str) -> dict[str, float]:
    """Prompt tokens by source from a Prometheus text exposition (summed over engines)."""
    totals = {source: 0.0 for source in SOURCES}
    pattern = re.compile(r'^' + re.escape(SOURCE_METRIC) + r'\{[^}]*source="([a-z_]+)"[^}]*\}\s+([0-9.eE+-]+)\s*$')
    for line in metrics_text.splitlines():
        match = pattern.match(line.strip())
        if match and match.group(1) in totals:
            totals[match.group(1)] += float(match.group(2))
    return totals


def source_delta(before: dict[str, float], after: dict[str, float]) -> dict[str, float]:
    return {source: after[source] - before[source] for source in SOURCES}


def hit_shares(delta: dict[str, float]) -> dict[str, float | None]:
    total = sum(delta.values())
    if total <= 0:
        return {"tier_hit_share": None, "gpu_hit_share": None, "recomputed_share": None}
    return {
        "tier_hit_share": delta["external_kv_transfer"] / total,
        "gpu_hit_share": delta["local_cache_hit"] / total,
        "recomputed_share": delta["local_compute"] / total,
    }


def consume_session_stream(lines: Iterable[str | bytes], request_started: float) -> dict[str, Any]:
    """TTFT, answer text and the usage block of one streamed chat completion."""
    ttft = None
    first_event = None
    parts: list[str] = []
    usage: dict[str, Any] = {}
    for payload in parse_sse_data(lines):
        if first_event is None and payload.get("choices"):
            first_event = time.monotonic() - request_started
        for choice in payload.get("choices") or []:
            content = (choice.get("delta") or {}).get("content")
            if isinstance(content, str) and content:
                if ttft is None:
                    ttft = time.monotonic() - request_started
                parts.append(content)
        if isinstance(payload.get("usage"), dict):
            usage = payload["usage"]
    details = usage.get("prompt_tokens_details") or {}
    return {
        "ttft_seconds": ttft,
        "first_event_seconds": first_event,
        "text": "".join(parts),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "cached_tokens": details.get("cached_tokens"),
    }


def chat_once(base_url: str, model: str, messages: list[dict[str, str]], timeout: float,
              cache_salt: str | None = None, max_tokens: int = OUTPUT_TOKENS) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0, "seed": 42,
        "stream": True, "stream_options": {"include_usage": True},
    }
    if cache_salt:
        body["cache_salt"] = cache_salt
    started = time.monotonic()
    try:
        with requests.post(f"{base_url.rstrip('/')}/chat/completions", json=body, stream=True,
                           headers={"Authorization": "Bearer none"}, timeout=(10, timeout)) as response:
            response.raise_for_status()
            result = consume_session_stream(response.iter_lines(decode_unicode=True), started)
        result.update(success=result["ttft_seconds"] is not None, error=None if result["ttft_seconds"] is not None
                      else "stream contained no generated content")
    except (requests.RequestException, ValueError) as error:
        result = {"ttft_seconds": None, "text": "", "prompt_tokens": None, "completion_tokens": None,
                  "cached_tokens": None, "success": False, "error": f"{type(error).__name__}: {error}"}
    result["e2e_seconds"] = time.monotonic() - started
    return result


def fetch_sources(server_root: str) -> dict[str, float]:
    response = requests.get(f"{server_root.rstrip('/')}/metrics", timeout=10)
    response.raise_for_status()
    return parse_source_tokens(response.text)


def make_token_counter(server_root: str, model: str) -> Callable[[str], int]:
    """Prompt-token count of a turn-1 request carrying the text, from the server's /tokenize."""
    def count(text: str) -> int:
        response = requests.post(f"{server_root.rstrip('/')}/tokenize", timeout=30, json={
            "model": model, "messages": first_messages(text), "add_generation_prompt": True})
        response.raise_for_status()
        return int(response.json()["count"])
    return count


# ---------------------------------------------------------------- statistics

def summarize_run(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Statistics of the turn-2 requests of one run."""
    ok = [r for r in records if r["success"]]
    ttfts = [r["ttft_seconds"] for r in ok]
    totals = {source: sum(r["source_tokens"][source] for r in ok) for source in SOURCES}
    summary = {
        "requests": len(records), "ok": len(ok),
        "ttft_p50_seconds": median(ttfts), "ttft_p95_seconds": nearest_rank_percentile(ttfts, 0.95),
        "e2e_p50_seconds": median([r["e2e_seconds"] for r in ok]),
        "source_tokens": totals,
        "requests_with_tier_hit": sum(hit_type(r) == "tier_hit" for r in ok),
    }
    summary.update(hit_shares(totals))
    return summary


HIT_TYPES = ("tier_hit", "gpu_hit", "mixed_hit", "miss")


def hit_type(record: dict[str, Any]) -> str:
    """Where most of a resumed turn's first-turn prefix came from.

    A tiny hit does not count: every request shares one 16-token template block, so "any hit"
    would label fully recomputed sessions as hits. A request is a tier hit (or GPU hit) when
    at least half of its turn-1 prompt tokens came from that source, mixed when the two together
    reach half, and a miss otherwise.
    """
    half = record["turn1_prompt_tokens"] / 2
    external = record["source_tokens"]["external_kv_transfer"]
    local = record["source_tokens"]["local_cache_hit"]
    if external >= half:
        return "tier_hit"
    if local >= half:
        return "gpu_hit"
    return "mixed_hit" if external + local >= half else "miss"


def split_by_hit(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Median TTFT by hit type (see hit_type)."""
    ok = [r for r in records if r["success"]]
    return {name: {"n": len(group), "ttft_p50_seconds": median(group)}
            for name in HIT_TYPES for group in [[r["ttft_seconds"] for r in ok if hit_type(r) == name]]}


def summarize_level(run_summaries: list[dict[str, Any]], all_records: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "runs": len(run_summaries),
        "run_summaries": run_summaries,
        "across_runs": {metric: across_runs([run[metric] for run in run_summaries]) for metric in ACROSS},
        "ttft_by_hit_type": split_by_hit(all_records),
    }


def compare_outputs(reference: dict[str, str], other: dict[str, str]) -> dict[str, Any]:
    """Compare turn-2 texts by key (run:session). Reports mismatches and first differing position."""
    keys = sorted(set(reference) & set(other))
    mismatches = []
    for key in keys:
        a, b = reference[key], other[key]
        if a != b:
            position = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
            mismatches.append({"key": key, "first_difference_char": position})
    return {"compared": len(keys), "mismatches": len(mismatches), "details": mismatches[:20],
            "only_in_reference": len(set(reference) - set(other)), "only_in_other": len(set(other) - set(reference))}


# ---------------------------------------------------------------- the experiment

def run_level(args: argparse.Namespace, length: int, count_tokens: Callable[[str], int]) -> dict[str, Any]:
    server_root = args.base_url.rsplit("/v1", 1)[0]
    per_session = length + OUTPUT_TOKENS + 40
    sessions_n = args.sessions or session_count(args.gpu_kv_tokens, per_session)
    run_summaries, all_records, outputs, turn1_outputs = [], [], {}, {}
    for run in range(1, args.runs + 1):
        seed = args.seed + run
        started = time.monotonic()
        sessions = []
        for index in range(sessions_n):
            context = build_context(seed, index, length, count_tokens)
            messages = first_messages(context)
            turn1 = chat_once(args.base_url, args.model, messages, args.timeout, args.cache_salt)
            if not turn1["success"]:
                raise RuntimeError(f"turn 1 failed (L={length} run={run} session={index}): {turn1['error']}")
            turn1_outputs[f"{run}:{index}"] = turn1["text"]
            sessions.append({"index": index, "messages": messages, "answer": turn1["text"],
                             "turn1_prompt_tokens": turn1["prompt_tokens"]})
        turn1_seconds = time.monotonic() - started
        if args.before_resume_cmd:
            subprocess.run(args.before_resume_cmd, shell=True, check=True)
        order = list(range(sessions_n))
        random.Random(seed).shuffle(order)
        records = []
        for position, index in enumerate(order):
            session = sessions[index]
            before = fetch_sources(server_root)
            result = chat_once(args.base_url, args.model, resume_messages(session["messages"], session["answer"]),
                               args.timeout, args.cache_salt)
            after = fetch_sources(server_root)
            result.update(length=length, run=run, session=index, position=position,
                          turn1_prompt_tokens=session["turn1_prompt_tokens"],
                          source_tokens=source_delta(before, after))
            records.append(result)
            outputs[f"{run}:{index}"] = result["text"]
        run_summary = summarize_run(records)
        run_summary.update(run=run, seed=seed, sessions=sessions_n, turn1_seconds=turn1_seconds,
                           capacity_exceeded_by=sessions_n * per_session / args.gpu_kv_tokens)
        run_summaries.append(run_summary)
        all_records.extend(records)
        print(f"L={length} run {run}/{args.runs}: ttft p50 {run_summary['ttft_p50_seconds']:.3f}s "
              f"tier {run_summary['tier_hit_share']} gpu {run_summary['gpu_hit_share']}", flush=True)
    level = summarize_level(run_summaries, all_records)
    level.update(length=length, sessions_per_run=sessions_n, requests=all_records, outputs=outputs,
                 turn1_outputs=turn1_outputs)
    return level


def run_experiment(args: argparse.Namespace) -> Path:
    server_root = args.base_url.rsplit("/v1", 1)[0]
    count_tokens = make_token_counter(server_root, args.model)
    sampler = GpuMemorySampler()
    sampler.start()
    started_at = datetime.now(timezone.utc)
    levels = [run_level(args, length, count_tokens) for length in args.lengths]
    peak = sampler.stop()
    out_dir = args.output_dir / args.arm
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"session_{started_at.strftime('%Y%m%dT%H%M%SZ')}.json"
    report = {
        "arm": args.arm, "generated_at_utc": started_at.isoformat(), "base_url": args.base_url, "model": args.model,
        "gpu_devices": gpu_info(), "peak_vram_mib": peak,
        "settings": {"lengths": args.lengths, "runs": args.runs, "seed": args.seed, "sessions_override": args.sessions,
                     "gpu_kv_tokens": args.gpu_kv_tokens, "output_tokens": OUTPUT_TOKENS,
                     "cache_salt_used": bool(args.cache_salt), "before_resume_cmd": args.before_resume_cmd},
        "levels": levels,
    }
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return path


def compare_main(args: argparse.Namespace) -> int:
    def load(path: Path, field: str) -> dict[int, dict[str, str]]:
        report = json.loads(path.read_text())
        return {level["length"]: level.get(field, {}) for level in report["levels"]}
    result = {}
    for field in ("turn1_outputs", "outputs"):  # turn 1 is a cold prefill in every arm: the sanity check
        reference, other = load(args.reference, field), load(args.other, field)
        result[field] = {str(length): compare_outputs(reference[length], other[length])
                         for length in sorted(set(reference) & set(other))}
    print(json.dumps(result, indent=2))
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run the experiment against a server")
    run.add_argument("--arm", required=True, help="label, e.g. a1-prefix-gpu")
    run.add_argument("--base-url", required=True, help="OpenAI-compatible base URL ending in /v1")
    run.add_argument("--model", required=True)
    run.add_argument("--gpu-kv-tokens", type=int, required=True,
                     help="GPU KV capacity in tokens, from the server's startup log")
    run.add_argument("--lengths", type=int, nargs="+", default=[1024, 2048, 4096])
    run.add_argument("--runs", type=int, default=5)
    run.add_argument("--seed", type=int, default=1000)
    run.add_argument("--sessions", type=int, default=0, help="override the computed number of sessions (smoke runs)")
    run.add_argument("--before-resume-cmd", default="", help="shell command run between turn 1 and the resumed turns (e.g. dropping the page cache)")
    run.add_argument("--cache-salt", default=None)
    run.add_argument("--timeout", type=float, default=300)
    run.add_argument("--output-dir", type=Path, default=Path("results/kv-offload"))
    cmp_ = sub.add_parser("compare", help="compare turn-2 outputs of two result files")
    cmp_.add_argument("reference", type=Path)
    cmp_.add_argument("other", type=Path)
    args = parser.parse_args(argv)
    if args.command == "run" and (min(args.lengths) < 64 or args.runs < 1 or args.gpu_kv_tokens < 1):
        parser.error("lengths must be >= 64; runs and gpu-kv-tokens must be positive")
    return args


def main() -> int:
    args = parse_args()
    if args.command == "compare":
        return compare_main(args)
    print(f"wrote {run_experiment(args)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
