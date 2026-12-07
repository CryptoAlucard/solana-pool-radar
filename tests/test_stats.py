from radar.stats import summarize


def _pool(address, score, source="new_pools", flags=None):
    return {
        "pool_address": address,
        "source": source,
        "risk_score": score,
        "score_finalized": True,
        "flags": flags or [],
        "initial_liquidity_usd": 1_000,
    }


def test_survival_rates_ignore_trending_and_unknown():
    pools = [
        _pool("a", 80, flags=["LOW-LIQ"]),
        _pool("b", 20),
        _pool("c", 90, source="trending", flags=["LOW-LIQ"]),
    ]
    checks = [
        {"pool_address": "a", "checkpoint": "1h", "status": "rugged"},
        {"pool_address": "b", "checkpoint": "1h", "status": "alive"},
        {"pool_address": "b", "checkpoint": "1h", "status": "unknown"},
        {"pool_address": "c", "checkpoint": "1h", "status": "dead"},
        {"pool_address": "a", "checkpoint": "24h", "status": "pending"},
    ]
    # The duplicate 1h row for b is unrealistic; keep one unknown as its own pool.
    checks[2]["pool_address"] = "d"
    pools.append({**_pool("d", 40), "score_finalized": True})
    stats = summarize(pools, checks)
    hour = stats["survival"]["1h"]
    assert stats["new_pools"]["seen"] == 3
    assert stats["trending_seen"] == 1
    assert stats["new_pools"]["flags"]["LOW-LIQ"] == 1
    assert hour["checked"] == 2
    assert hour["unknown"] == 1
    assert hour["rugged"] == 1
    assert hour["dead"] == 0
    assert hour["failed_pct"] == 50.0
    assert hour["pending"] == 0
    assert stats["survival"]["24h"]["pending"] == 1
    assert hour["pearson_r"] is None


def test_correlation_is_positive_when_high_scores_fail():
    pools = [
        _pool("p1", 10),
        _pool("p2", 20),
        _pool("p3", 30),
        _pool("p4", 80),
        _pool("p5", 90),
    ]
    checks = [
        {"pool_address": "p1", "checkpoint": "1h", "status": "alive"},
        {"pool_address": "p2", "checkpoint": "1h", "status": "alive"},
        {"pool_address": "p3", "checkpoint": "1h", "status": "alive"},
        {"pool_address": "p4", "checkpoint": "1h", "status": "dead"},
        {"pool_address": "p5", "checkpoint": "1h", "status": "rugged"},
    ]
    hour = summarize(pools, checks)["survival"]["1h"]
    assert hour["checked"] == 5
    assert hour["failed_pct"] == 40.0
    assert hour["pearson_r"] is not None
    assert hour["pearson_r"] > 0.5
    assert hour["mean_score_failed"] == 85
    assert hour["mean_score_alive"] == 20
    assert hour["by_band"]["lower"]["alive"] == 3
    assert hour["by_band"]["high"]["rugged"] == 1
    assert summarize(pools, checks)["new_pools"]["median_score"] == 30
