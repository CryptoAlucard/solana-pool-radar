from radar.survival import classify, evaluate_checkpoint, select_ohlcv_close


def test_liquidity_thresholds():
    assert classify(10_000, 500, 1, 1)[0] == "rugged"
    assert classify(1_000, 100, 1, 1)[0] == "rugged"
    assert classify(1_000, 101, 1, 1)[0] == "dead"
    assert classify(1_000, 300, 1, 1)[0] == "dead"
    assert classify(1_000, 301, 1, 1)[0] == "alive"
    assert classify(10_000, 8_000, 1, 0.5)[0] == "alive"


def test_price_drop_of_90_percent_is_rugged_even_when_liquidity_holds():
    assert classify(10_000, 9_000, 1, 0.1)[0] == "rugged"
    assert classify(10_000, 9_000, 1, 0.11)[0] == "alive"
    assert classify(1_000, 900, 1, 0)[0] == "rugged"


def test_missing_readings():
    assert classify(1_000, None, 1, None)[0] == "unknown"
    assert classify(1_000, None, 1, 0.8)[0] == "unknown"
    assert classify(1_000, None, 1, 0.05)[0] == "rugged"
    assert classify(None, 100, None, None)[0] == "unknown"
    status, note = classify(1_000, 900, 1, None)
    assert status == "alive"
    assert "price was missing" in note


def test_negative_prices_are_ignored():
    assert classify(1_000, 900, 1, -1)[0] == "alive"


def test_ohlcv_wick_does_not_change_the_class():
    result = evaluate_checkpoint(
        initial_liquidity=10_000,
        initial_price=1,
        initial_volume=100,
        spot_liquidity=9_000,
        spot_price=0.8,
        spot_volume=40,
        ohlcv_close=0.8,
        ohlcv_low=0.05,
        lag_seconds=30,
    )
    assert result.status == "alive"
    assert result.price_used == 0.8
    assert "wick" in result.note
    assert result.volume_change_pct == -60


def test_late_recheck_is_labeled():
    result = evaluate_checkpoint(
        initial_liquidity=10_000,
        initial_price=1,
        initial_volume=None,
        spot_liquidity=2_000,
        spot_price=0.5,
        spot_volume=None,
        ohlcv_close=None,
        ohlcv_low=None,
        lag_seconds=1800,
    )
    assert result.status == "dead"
    assert result.price_used == 0.5
    assert "30 minutes" in result.note
    assert "live pool snapshot" in result.note


def test_select_ohlcv_close_prefers_the_covering_candle():
    candles = [
        [1_000, 1, 2, 0.4, 0.9, 5],
        [1_300, 0.9, 1, 0.2, 0.5, 3],
    ]
    close, low = select_ohlcv_close(candles, due_ts=1_400, bucket=300)
    assert close == 0.5
    assert low == 0.2
    later, _low = select_ohlcv_close(candles, due_ts=2_000, bucket=300)
    assert later == 0.5
    missing, _none = select_ohlcv_close([], due_ts=1_400, bucket=300)
    assert missing is None


def test_select_ohlcv_accepts_millisecond_timestamps():
    close, _low = select_ohlcv_close(
        [[1_700_000_000_000, 2, 3, 1, 2.5, 1]],
        due_ts=1_700_000_100,
        bucket=300,
    )
    assert close == 2.5
