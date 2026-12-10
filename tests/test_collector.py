import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from radar.collector import run_cycle
from radar.db import Database
from radar.parse import parse_pool_list
from radar.solana_mint import MintRead

FIXTURES = Path(__file__).resolve().parent / "fixtures"
NOW = datetime(2026, 12, 7, 13, 0, tzinfo=timezone.utc)


class FakeClient:
    def __init__(self, new_payload, info_payload, multi_payload=None, ohlcv_payload=None, mode="keyless"):
        self.settings = type("Settings", (), {"mode": mode})()
        self.requests_made = 0
        self.pro_blocked = False
        self.supports_pro = mode == "pro"
        self.calls = []
        self._new = new_payload
        self._info = info_payload
        self._multi = multi_payload or {"data": []}
        self._ohlcv = ohlcv_payload or {"data": {"attributes": {"ohlcv_list": []}}}
        self._mega = None
        self._top = None
        self._chart = None

    def new_pools(self, page=1):
        self.calls.append(("new_pools", page))
        return self._new

    def trending_pools(self, page=1):
        self.calls.append(("trending", page))
        return {"data": []}

    def token_info(self, address):
        self.calls.append(("info", address))
        return self._info

    def pools_multi(self, addresses):
        self.calls.append(("multi", tuple(addresses)))
        return self._multi

    def pool_ohlcv(self, address, **kwargs):
        self.calls.append(("ohlcv", address, kwargs.get("before_timestamp")))
        return self._ohlcv

    def megafilter_newest(self):
        self.calls.append(("mega",))
        return self._mega

    def top_holders(self, address):
        self.calls.append(("top", address))
        return self._top

    def holders_chart(self, address):
        self.calls.append(("chart", address))
        return self._chart


def _reader(address):
    _reader.calls.append(address)
    return MintRead(False, False, 6, "spl-token")


_reader.calls = []


def test_cycle_scores_captured_pool_and_later_recheck_marks_it_rugged(tmp_path):
    new_payload = json.loads((FIXTURES / "new_pools_page.json").read_text())
    info_payload = json.loads((FIXTURES / "token_info_att.json").read_text())
    pool = parse_pool_list(new_payload)[0]
    due = NOW + timedelta(hours=1)
    candle_ts = int(due.timestamp()) - 60
    client = FakeClient(
        new_payload,
        info_payload,
        multi_payload={
            "data": [
                {
                    "type": "pool",
                    "attributes": {
                        "address": pool.pool_address,
                        "reserve_in_usd": "5",
                        "base_token_price_usd": "0.000000056",
                        "quote_token_price_usd": "140",
                        "volume_usd": {"h1": "1"},
                    },
                    "relationships": {
                        "base_token": {"data": {"id": "solana_" + pool.base_token_address, "type": "token"}}
                    },
                }
            ]
        },
        ohlcv_payload={"data": {"attributes": {"ohlcv_list": [[candle_ts, 1, 1, 1e-9, 5.6e-8, 3]]}}},
    )
    db = Database(tmp_path / "radar.db")
    _reader.calls = []
    first = run_cycle(db, client, now=NOW, solana_reader=_reader, rpc_budget=5)
    assert first.discovered == 1
    assert first.scored == 1
    assert ("top", pool.base_token_address) not in client.calls
    stored = db.list_pools()[0]
    assert stored["risk_score"] == 40
    assert stored["mint_source"] == "geckoterminal+solana_rpc"
    assert stored["checks"]["1h"]["status"] == "pending"
    assert stored["initial_liquidity_usd"] == 114.4146

    second = run_cycle(db, client, now=NOW + timedelta(hours=2), solana_reader=_reader)
    assert second.rechecked == 1
    again = db.list_pools()[0]
    assert again["initial_liquidity_usd"] == 114.4146
    assert again["checks"]["1h"]["status"] == "rugged"
    assert again["checks"]["24h"]["status"] == "pending"
    assert "wick" in again["checks"]["1h"]["note"]
    stats_pools = db.pool_summaries()
    from radar.stats import summarize

    hour = summarize(stats_pools, db.check_rows())["survival"]["1h"]
    assert hour["rugged"] == 1
    assert hour["failed_pct"] == 100.0
    db.close()


def test_pro_enrichment_fills_holders_without_rewriting_a_keyless_path(tmp_path):
    mint = "Mint111111111111111111111111111111111111111"
    payload = {
        "data": [
            {
                "type": "pool",
                "attributes": {
                    "address": "Pool111111111111111111111111111111111111111",
                    "name": "TEST / SOL",
                    "pool_created_at": "2026-12-07T12:00:00Z",
                    "reserve_in_usd": "80000",
                    "base_token_price_usd": "1",
                    "quote_token_price_usd": "100",
                    "fdv_usd": "1000",
                    "price_change_percentage": {"h1": "1"},
                    "volume_usd": {"h1": "50"},
                    "transactions": {
                        "h1": {"buys": 10, "sells": 10, "buyers": 10, "sellers": 10, "unique_traders": 100}
                    },
                },
                "relationships": {
                    "base_token": {"data": {"id": "solana_" + mint, "type": "token"}},
                    "quote_token": {"data": {"id": "solana_So11111111111111111111111111111111111111112", "type": "token"}},
                    "dex": {"data": {"id": "raydium", "type": "dex"}},
                },
            }
        ]
    }
    info = {
        "data": {
            "attributes": {
                "gt_score": 80,
                "mint_authority": "no",
                "freeze_authority": "no",
                "is_honeypot": False,
                "holders": {"count": None, "distribution_percentage": None},
                "developer_holding_percentage": None,
                "name": "Test",
                "symbol": "TEST",
            }
        }
    }
    client = FakeClient(payload, info, mode="pro")
    client._top = {
        "data": {
            "attributes": {
                "holders": [
                    {"percentage": "25", "label": "dev wallet"},
                    {"percentage": "4", "label": "Wallet 2"},
                ]
            }
        }
    }
    client._chart = {"data": {"attributes": {"token_holders_list": [[1, 8], [2, 10]]}}}
    client._mega = {"data": []}
    db = Database(tmp_path / "radar.db")
    run_cycle(db, client, now=NOW, solana_reader=lambda _address: None)
    stored = db.list_pools()[0]
    assert stored["holders_count"] == 10
    assert stored["holders_source"] == "holders_chart"
    assert stored["dev_holder_pct"] == 25
    assert stored["risk_score"] == 70
    assert "DEV>=20%" in stored["flags"]
    assert "FEW-HOLDERS" in stored["flags"]
    assert ("mega",) in client.calls
    assert ("top", mint) in client.calls
    db.close()
