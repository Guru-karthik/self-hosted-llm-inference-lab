from benchmark.tenant_timing import filler_count, summarize_case


def pair(shared, fresh, again, shared_hit="miss", again_hit="gpu_hit"):
    make = lambda t, h: {"ttft_seconds": t, "hit_type": h}
    return {"shared": make(shared, shared_hit), "fresh": make(fresh, "miss"), "same_tenant": make(again, again_hit)}


def test_filler_count_covers_one_and_a_half_gpu_caches():
    assert filler_count(18720, 2048) * 2048 >= 1.5 * 18720


def test_summary_counts_cross_tenant_hits_and_fast_requests():
    pairs = [pair(0.05, 0.4, 0.05, shared_hit="tier_hit"), pair(0.41, 0.4, 0.05), pair(0.2, 0.4, 0.05, "mixed_hit")]
    summary = summarize_case(pairs)
    assert summary["cross_tenant_cache_hits"] == 2
    assert summary["shared_faster_than_fresh_by_half"] == 1
    assert summary["shared_hit_types"] == {"tier_hit": 1, "miss": 1, "mixed_hit": 1}
    assert summary["pairs"] == 3
