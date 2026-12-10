import json
from pathlib import Path

from radar.parse import parse_holders_chart, parse_pool_list, parse_token_info, parse_top_holders
from radar.scoring import ScoreInput, score_pool

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SOL = "So11111111111111111111111111111111111111112"


def test_captured_new_pool_and_token_info_thin_curve_is_elevated():
    """Keyless payloads captured 2026-12-07 for the att/SOL pool."""
    pools = parse_pool_list(json.loads((FIXTURES / "new_pools_page.json").read_text()))
    facts = parse_token_info(json.loads((FIXTURES / "token_info_att.json").read_text()))
    assert len(pools) == 1
    pool = pools[0]
    assert pool.name == "att / SOL"
    assert pool.dex == "pump-fun"
    assert pool.base_token_address == "2dMrDNKSEitb3hgjZJkXizoyRQ4bBKYbUkXyWoKnpump"
    assert pool.liquidity_usd == 114.4146
    assert pool.unique_traders == 4
    assert pool.buys == 27 and pool.sells == 24
    assert pool.network == "solana"
    assert facts is not None
    assert facts.gt_score == 19.74025974025974
    assert facts.mint_authority == "no"
    assert facts.freeze_authority == "no"
    assert facts.is_honeypot == "unknown"
    assert facts.holders_count is None
    assert facts.dev_holder_pct == 0
    result = score_pool(
        ScoreInput(
            liquidity_usd=pool.liquidity_usd,
            unique_traders=pool.unique_traders,
            buys=pool.buys,
            sells=pool.sells,
            buyers=pool.buyers,
            sellers=pool.sellers,
            activity_window=pool.activity_window,
            gt_score=facts.gt_score,
            mint_authority=facts.mint_authority,
            freeze_authority=facts.freeze_authority,
            is_honeypot=facts.is_honeypot,
            holders_count=facts.holders_count,
            top10_holder_pct=facts.top10_holder_pct,
            dev_holder_pct=facts.dev_holder_pct,
            dex=pool.dex,
            launchpad=facts.launchpad,
        )
    )
    assert facts.launchpad["completed"] is False
    assert result.score == 40
    assert result.band == "elevated"
    assert result.flags == ["THIN-CURVE", "LOW-LIQ", "FEW-TRADERS", "GT<40"]


def test_subject_token_is_the_non_quote_side():
    payload = {
        "data": [
            {
                "type": "pool",
                "attributes": {
                    "address": "Pool111111111111111111111111111111111111111",
                    "name": "SOL / MEME",
                    "reserve_in_usd": "1000",
                    "base_token_price_usd": "140",
                    "quote_token_price_usd": "0.5",
                    "volume_usd": {"h1": "10"},
                    "transactions": {"m5": {"buys": 1, "sells": 1, "buyers": 1, "sellers": 1}},
                },
                "relationships": {
                    "base_token": {"data": {"id": "solana_" + SOL, "type": "token"}},
                    "quote_token": {"data": {"id": "solana_Meme111111111111111111111111111111111111111", "type": "token"}},
                    "dex": {"data": {"id": "orca", "type": "dex"}},
                },
            }
        ]
    }
    pool = parse_pool_list(payload)[0]
    assert pool.base_token_address.startswith("Meme")
    assert pool.price_usd == 0.5
    assert pool.activity_window == "m5"
    assert pool.dex == "orca"


def test_holder_parsers():
    top, dev = parse_top_holders(
        {
            "data": {
                "attributes": {
                    "holders": [
                        {"percentage": "25.5", "label": "dev wallet"},
                        {"percentage": "4", "label": "Wallet 2"},
                    ]
                }
            }
        }
    )
    assert top == 25.5
    assert dev == 25.5
    assert parse_top_holders({"data": {"attributes": {"holders": [{"percentage": "3", "label": "device maker"}]}}}) == (
        3,
        None,
    )
    assert parse_holders_chart({"data": {"attributes": {"token_holders_list": [[1, 8], [2, 12]]}}}) == 12
    assert parse_holders_chart({"data": [{"timestamp": 1, "count": 4}, {"timestamp": 3, "holders": 9}]}) == 9
