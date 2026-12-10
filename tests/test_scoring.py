from radar.scoring import (
    FLAG_DEV,
    FLAG_FEW_TRADERS,
    FLAG_GT,
    FLAG_HOLDERS,
    FLAG_LOW_LIQ,
    FLAG_MINT,
    FLAG_OPEN_AMM,
    FLAG_THIN_CURVE,
    SCORED_COMPONENTS,
    WEIGHTS,
    ScoreInput,
    band_for,
    component_rules,
    pool_type,
    score_pool,
)


def _reason(result, code):
    return next(reason for reason in result.reasons if reason.code == code)


def _base(**overrides):
    data = dict(
        liquidity_usd=100_000,
        unique_traders=100,
        buys=40,
        sells=40,
        buyers=30,
        sellers=30,
        activity_window="h1",
        gt_score=80,
        mint_authority="no",
        freeze_authority="no",
        is_honeypot=False,
        holders_count=500,
        top10_holder_pct=10,
        dev_holder_pct=1,
        top_holder_pct=2,
    )
    data.update(overrides)
    return score_pool(ScoreInput(**data))


def test_scored_weights_sum_to_100_and_rubric_lists_every_component():
    # The two scored tiers never stack: thin curve reserve only applies to bonding curves.
    assert WEIGHTS["pool_type"] == 70
    assert WEIGHTS["thin_curve_reserve"] == 40
    assert {item["code"]: item["max"] for item in component_rules()} == WEIGHTS
    assert [item["code"] for item in component_rules()][:2] == list(SCORED_COMPONENTS)


def test_worst_case_hits_every_cap():
    result = score_pool(
        ScoreInput(
            liquidity_usd=10,
            unique_traders=1,
            gt_score=1,
            mint_authority="yes",
            freeze_authority="yes",
            is_honeypot=True,
            holders_count=1,
            dev_holder_pct=50,
            top10_holder_pct=90,
        )
    )
    assert result.score == 70
    assert result.band == "high"
    curve = score_pool(ScoreInput(liquidity_usd=10, launchpad={"completed": False}))
    assert curve.score == 40
    assert curve.band == "elevated"
    assert FLAG_LOW_LIQ in result.flags
    assert FLAG_MINT in result.flags
    assert FLAG_DEV in result.flags


CURVE = {"completed": False}
GRADUATED = {"completed": True}


def test_calm_pool_scores_zero():
    result = _base(launchpad=CURVE)
    assert result.score == 0
    assert result.band == "lower"
    assert result.flags == []


def test_open_amm_or_graduated_pool_is_high():
    for overrides in ({}, {"dex": "PumpSwap"}, {"dex": "Pump.fun", "launchpad": GRADUATED}):
        result = _base(**overrides)
        assert result.score == 70
        assert result.band == "high"
        assert FLAG_OPEN_AMM in result.flags


def test_thin_bonding_curve_is_elevated():
    thin = _base(launchpad=CURVE, liquidity_usd=999)
    assert thin.score == 40
    assert thin.band == "elevated"
    assert FLAG_THIN_CURVE in thin.flags
    missing = _base(launchpad=CURVE, liquidity_usd=None)
    assert missing.score == 40
    at_threshold = _base(launchpad=CURVE, liquidity_usd=1_000)
    assert at_threshold.score == 0
    assert at_threshold.band == "lower"


def test_thin_reserve_does_not_lower_an_amm_pool():
    result = _base(dex="Meteora DAMM V2", liquidity_usd=5)
    assert result.score == 70
    assert result.band == "high"


def test_pool_type_uses_launchpad_then_dex_name():
    assert pool_type("PumpSwap", CURVE)[0] == "curve"
    assert pool_type("Meteora DBC", GRADUATED)[0] == "amm"
    assert pool_type("pump-fun", None)[0] == "curve"
    assert pool_type("Meteora DBC", None)[0] == "curve"
    assert pool_type("PumpSwap", None)[0] == "amm"
    assert pool_type("Meteora DAMM V2", {})[0] == "amm"
    assert pool_type(None, None)[0] == "amm"


def test_context_checks_keep_their_flags_but_add_nothing():
    result = _base(launchpad=CURVE, liquidity_usd=50, unique_traders=2, mint_authority="yes")
    assert result.score == 40
    assert FLAG_LOW_LIQ in result.flags
    assert FLAG_FEW_TRADERS in result.flags
    assert FLAG_MINT in result.flags
    assert _reason(result, "mint_authority").status == "context"


def test_missing_inputs_use_partial_penalties_except_honeypot():
    result = score_pool(ScoreInput())
    points = {reason.code: reason.points for reason in result.reasons}
    assert points == {
        "pool_type": 70,
        "thin_curve_reserve": 0,
        "liquidity": 9,
        "activity": 6,
        "gt_score": 6,
        "mint_authority": 6,
        "freeze_authority": 4,
        "honeypot": 0,
        "holders": 2,
        "concentration": 3,
    }
    assert result.score == 70
    assert _reason(result, "honeypot").status == "unknown"


def test_liquidity_boundaries():
    assert _reason(_base(liquidity_usd=999), "liquidity").points == 18
    assert FLAG_LOW_LIQ in _base(liquidity_usd=999).flags
    assert _reason(_base(liquidity_usd=1_000), "liquidity").points == 15
    assert _reason(_base(liquidity_usd=4_999), "liquidity").points == 15
    low = _base(liquidity_usd=5_000)
    assert _reason(low, "liquidity").points == 8
    assert FLAG_LOW_LIQ not in low.flags
    assert _reason(_base(liquidity_usd=14_999), "liquidity").points == 8
    assert _reason(_base(liquidity_usd=15_000), "liquidity").points == 3
    assert _reason(_base(liquidity_usd=49_999), "liquidity").points == 3
    assert _reason(_base(liquidity_usd=50_000), "liquidity").points == 0


def test_trader_boundaries_and_fallbacks():
    assert _reason(_base(unique_traders=4), "activity").points == 14
    assert FLAG_FEW_TRADERS in _base(unique_traders=4).flags
    assert _reason(_base(unique_traders=5), "activity").points == 11
    assert _reason(_base(unique_traders=9), "activity").points == 11
    ten = _base(unique_traders=10)
    assert _reason(ten, "activity").points == 6
    assert FLAG_FEW_TRADERS not in ten.flags
    assert _reason(_base(unique_traders=24), "activity").points == 6
    assert _reason(_base(unique_traders=25), "activity").points == 2
    assert _reason(_base(unique_traders=79), "activity").points == 2
    assert _reason(_base(unique_traders=80), "activity").points == 0
    zero = _base(unique_traders=0, buyers=50, sellers=50)
    assert _reason(zero, "activity").points == 14
    fallback = _base(unique_traders=None, buyers=3, sellers=2, buys=100, sells=100)
    assert _reason(fallback, "activity").points == 11
    assert "buyers+sellers" in _reason(fallback, "activity").detail
    buys = _base(unique_traders=None, buyers=None, sellers=None, buys=1, sells=1)
    assert _reason(buys, "activity").points == 14


def test_gt_mint_freeze_honeypot_and_holders():
    assert _reason(_base(gt_score=19.9), "gt_score").points == 14
    assert FLAG_GT in _base(gt_score=39.9).flags
    at_40 = _base(gt_score=40)
    assert _reason(at_40, "gt_score").points == 5
    assert FLAG_GT not in at_40.flags
    assert _reason(_base(gt_score=59.9), "gt_score").points == 5
    assert _reason(_base(gt_score=60), "gt_score").points == 2
    assert _reason(_base(gt_score=74.9), "gt_score").points == 2
    assert _reason(_base(gt_score=75), "gt_score").points == 0
    assert _reason(_base(mint_authority="yes"), "mint_authority").points == 14
    assert _reason(_base(mint_authority=None), "mint_authority").points == 6
    assert _reason(_base(freeze_authority="yes"), "freeze_authority").points == 10
    assert _reason(_base(freeze_authority=None), "freeze_authority").points == 4
    assert _reason(_base(is_honeypot="unknown"), "honeypot").points == 0
    assert _reason(_base(is_honeypot="unknown"), "honeypot").status == "unknown"
    assert _reason(_base(is_honeypot=True), "honeypot").points == 16
    few = _base(holders_count=19)
    assert _reason(few, "holders").points == 6
    assert FLAG_HOLDERS in few.flags
    assert _reason(_base(holders_count=20), "holders").points == 4
    assert _reason(_base(holders_count=49), "holders").points == 4
    assert _reason(_base(holders_count=50), "holders").points == 2
    assert _reason(_base(holders_count=149), "holders").points == 2
    assert _reason(_base(holders_count=150), "holders").points == 0


def test_concentration_takes_the_higher_side_and_keeps_both_flags():
    both = _base(dev_holder_pct=25, top10_holder_pct=80, top_holder_pct=None)
    reason = _reason(both, "concentration")
    assert reason.points == 8
    assert reason.flags == [FLAG_DEV, "TOP10"]
    mild = _base(dev_holder_pct=19.9, top10_holder_pct=None, top_holder_pct=None)
    assert _reason(mild, "concentration").points == 4
    assert _reason(mild, "concentration").flags == []
    top = _base(dev_holder_pct=None, top10_holder_pct=50, top_holder_pct=10)
    assert _reason(top, "concentration").points == 5
    assert _reason(_base(dev_holder_pct=None, top10_holder_pct=None, top_holder_pct=None), "concentration").points == 3


def test_bands():
    assert band_for(0) == "lower"
    assert band_for(39) == "lower"
    assert band_for(40) == "elevated"
    assert band_for(69) == "elevated"
    assert band_for(70) == "high"
    assert band_for(100) == "high"
