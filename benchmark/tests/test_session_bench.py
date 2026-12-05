import json

import pytest

from benchmark.session_bench import (
    build_context,
    compare_outputs,
    consume_session_stream,
    first_messages,
    hit_type,
    hit_shares,
    parse_args,
    parse_source_tokens,
    resume_messages,
    session_count,
    source_delta,
    split_by_hit,
    summarize_level,
    summarize_run,
)


def fake_count(text: str) -> int:
    """Roughly two characters per token, plus a fixed template overhead."""
    return sum(max(1, len(word) // 2) for word in text.split()) + 10


def test_build_context_hits_target_and_is_deterministic():
    first = build_context(7, 0, 1024, fake_count)
    assert fake_count(first) == 1024
    assert build_context(7, 0, 1024, fake_count) == first


def test_build_context_differs_between_sessions_and_seeds():
    texts = {build_context(seed, session, 512, fake_count) for seed in (1, 2) for session in (0, 1)}
    assert len(texts) == 4
    # No shared prefix between sessions: the very first words differ.
    assert build_context(1, 0, 512, fake_count)[:20] != build_context(1, 1, 512, fake_count)[:20]


def test_session_count_exceeds_twice_the_capacity():
    sessions = session_count(18720, 4200)
    assert sessions * 4200 > 2 * 18720
    assert (sessions - 1) * 4200 <= 2 * 18720
    assert session_count(100, 4200) == 4  # minimum
    with pytest.raises(ValueError):
        session_count(0, 100)


def test_resume_messages_keep_the_first_turn_as_prefix():
    first = first_messages("context")
    second = resume_messages(first, "answer")
    assert second[: len(first)] == first
    assert [m["role"] for m in second] == ["user", "assistant", "user"]


METRICS = """\
# TYPE vllm:prompt_tokens_by_source_total counter
vllm:prompt_tokens_by_source_total{engine="0",model_name="m",source="local_compute"} 100.0
vllm:prompt_tokens_by_source_total{engine="0",model_name="m",source="local_cache_hit"} 40.0
vllm:prompt_tokens_by_source_total{engine="0",model_name="m",source="external_kv_transfer"} 8.0
vllm:prompt_tokens_by_source_created{engine="0",model_name="m",source="local_compute"} 1.79e+09
"""


def test_parse_source_tokens_ignores_created_series():
    assert parse_source_tokens(METRICS) == {
        "local_compute": 100.0, "local_cache_hit": 40.0, "external_kv_transfer": 8.0}
    assert parse_source_tokens("") == {"local_compute": 0.0, "local_cache_hit": 0.0, "external_kv_transfer": 0.0}


def test_hit_shares_and_delta():
    before = parse_source_tokens(METRICS)
    after = {"local_compute": 110.0, "local_cache_hit": 40.0, "external_kv_transfer": 38.0}
    delta = source_delta(before, after)
    assert delta == {"local_compute": 10.0, "local_cache_hit": 0.0, "external_kv_transfer": 30.0}
    shares = hit_shares(delta)
    assert shares["tier_hit_share"] == 0.75 and shares["recomputed_share"] == 0.25
    assert hit_shares({"local_compute": 0.0, "local_cache_hit": 0.0, "external_kv_transfer": 0.0})["tier_hit_share"] is None


def test_consume_session_stream_reads_text_ttft_and_cached_tokens(monkeypatch):
    monkeypatch.setattr("benchmark.session_bench.time.monotonic", lambda: 2.5)
    lines = [
        'data: {"choices":[{"delta":{"role":"assistant"}}]}',
        'data: {"choices":[{"delta":{"content":"he"}}]}',
        'data: {"choices":[{"delta":{"content":"llo"}}]}',
        'data: {"choices":[],"usage":{"prompt_tokens":1000,"completion_tokens":2,'
        '"prompt_tokens_details":{"cached_tokens":960}}}',
        "data: [DONE]",
    ]
    result = consume_session_stream(lines, request_started=2.0)
    assert result == {"ttft_seconds": 0.5, "first_event_seconds": 0.5, "text": "hello", "prompt_tokens": 1000,
                      "completion_tokens": 2, "cached_tokens": 960}


def test_consume_session_stream_without_usage_details():
    result = consume_session_stream(['data: {"choices":[{"delta":{"content":"x"}}]}', "data: [DONE]"], 0.0)
    assert result["cached_tokens"] is None and result["prompt_tokens"] is None


def record(ttft, compute, gpu, tier, ok=True):
    return {"success": ok, "ttft_seconds": ttft if ok else None, "e2e_seconds": ttft + 0.4, "turn1_prompt_tokens": 1000,
            "source_tokens": {"local_compute": compute, "local_cache_hit": gpu, "external_kv_transfer": tier}}


def test_summarize_run_and_split_by_hit():
    records = [record(0.1, 0, 0, 1000), record(0.3, 1000, 0, 0), record(0.05, 0, 1000, 0), record(0.0, 0, 0, 0, ok=False)]
    run = summarize_run(records)
    assert run["ok"] == 3 and run["requests_with_tier_hit"] == 1
    assert run["tier_hit_share"] == pytest.approx(1000 / 3000)
    split = split_by_hit(records)
    assert split["tier_hit"]["ttft_p50_seconds"] == 0.1
    assert split["miss"]["ttft_p50_seconds"] == 0.3
    assert split["gpu_hit"]["n"] == 1


def test_summarize_level_gives_interval_across_runs():
    runs = [summarize_run([record(0.1 + 0.01 * i, 0, 0, 1000)]) for i in range(5)]
    level = summarize_level(runs, [])
    stats = level["across_runs"]["ttft_p50_seconds"]
    assert stats["n"] == 5 and stats["ci95_low"] < stats["mean"] < stats["ci95_high"]


def test_compare_outputs_reports_first_difference():
    reference = {"1:0": "same", "1:1": "abcdef", "1:2": "x"}
    other = {"1:0": "same", "1:1": "abcxef", "1:3": "y"}
    result = compare_outputs(reference, other)
    assert result["compared"] == 2 and result["mismatches"] == 1
    assert result["details"] == [{"key": "1:1", "first_difference_char": 3}]
    assert result["only_in_reference"] == 1 and result["only_in_other"] == 1


def test_parse_args_rejects_bad_values():
    with pytest.raises(SystemExit):
        parse_args(["run", "--arm", "a", "--base-url", "u", "--model", "m", "--gpu-kv-tokens", "0"])
    args = parse_args(["run", "--arm", "a", "--base-url", "u", "--model", "m", "--gpu-kv-tokens", "100"])
    assert args.lengths == [1024, 2048, 4096] and args.runs == 5
    assert json.dumps(args.output_dir.as_posix()) == '"results/kv-offload"'


def test_hit_type_ignores_the_shared_template_block():
    base = {"turn1_prompt_tokens": 1000}
    def kind(compute, gpu, tier):
        return hit_type({**base, "source_tokens": {"local_compute": compute, "local_cache_hit": gpu,
                                                    "external_kv_transfer": tier}})
    assert kind(1000, 16, 0) == "miss"          # only the shared 16-token block was cached
    assert kind(60, 16, 980) == "tier_hit"
    assert kind(60, 980, 0) == "gpu_hit"
    assert kind(60, 300, 300) == "mixed_hit"
