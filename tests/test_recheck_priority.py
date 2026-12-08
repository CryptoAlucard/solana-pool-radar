import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from radar.collector import MULTI_BATCH, run_cycle
from radar.db import Database
from radar.timeutil import iso

FIXTURES = Path(__file__).resolve().parent / "fixtures"
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def _pool_item(index: int) -> dict:
    pool = f"Pool{index:040d}"
    mint = f"Mint{index:040d}"
    return {
        "type": "pool",
        "attributes": {
            "address": pool,
            "name": f"T{index} / SOL",
            "pool_created_at": "2026-12-08T11:00:00Z",
            "reserve_in_usd": "1000",
            "base_token_price_usd": "0.01",
            "quote_token_price_usd": "140",
            "volume_usd": {"h1": "10"},
            "transactions": {"h1": {"buys": 1, "sells": 1, "buyers": 1, "sellers": 1}},
        },
        "relationships": {
            "base_token": {"data": {"id": "solana_" + mint, "type": "token"}},
            "quote_token": {"data": {"id": "solana_So11111111111111111111111111111111111111112", "type": "token"}},
        },
    }


class RecordingClient:
    def __init__(self, new_payload):
        self.settings = type("Settings", (), {"mode": "pro"})()
        self.requests_made = 0
        self.pro_blocked = False
        self.supports_pro = False
        self.calls = []
        self._new = new_payload

    def new_pools(self, page=1):
        self.calls.append(("new_pools", page))
        return self._new if page == 1 else {"data": []}

    def trending_pools(self, page=1):
        self.calls.append(("trending", page))
        return {"data": []}

    def token_info(self, address):
        self.calls.append(("info", address))
        return {"data": {"attributes": {}}}

    def pools_multi(self, addresses):
        self.calls.append(("multi", len(addresses)))
        return {
            "data": [
                {
                    "type": "pool",
                    "attributes": {
                        "address": address,
                        "reserve_in_usd": "900",
                        "base_token_price_usd": "0.01",
                        "quote_token_price_usd": "140",
                        "volume_usd": {"h1": "5"},
                    },
                    "relationships": {},
                }
                for address in addresses
            ]
        }

    def pool_ohlcv(self, address, **kwargs):
        self.calls.append(("ohlcv", address))
        return {"data": {"attributes": {"ohlcv_list": []}}}

    def megafilter_newest(self):
        return None


def _seed_due_checks(db: Database, count: int, due_at: datetime) -> None:
    for index in range(count):
        address = f"Old{index:041d}"
        db.insert_new_pool(
            {
                "pool_address": address,
                "network": "solana",
                "source": "new_pools",
                "first_seen_at": iso(due_at - timedelta(hours=1)),
                "last_seen_at": iso(due_at - timedelta(hours=1)),
                "initial_liquidity_usd": 1000.0,
                "initial_price_usd": 0.01,
            },
            [("1h", iso(due_at))],
        )


def _names(calls):
    return [call[0] for call in calls]


def test_due_rechecks_run_before_discovery_in_batches_of_30(tmp_path):
    db = Database(tmp_path / "radar.db")
    _seed_due_checks(db, 75, NOW - timedelta(minutes=1))
    client = RecordingClient({"data": [_pool_item(1)]})
    stats = run_cycle(db, client, now=NOW, solana_reader=lambda _a: None, ohlcv_budget=0)
    names = _names(client.calls)
    assert "multi" in names and "new_pools" in names
    assert names.index("multi") < names.index("new_pools")
    multi_sizes = [call[1] for call in client.calls if call[0] == "multi"]
    assert multi_sizes == [30, 30, 15]
    assert max(multi_sizes) <= MULTI_BATCH
    assert stats.rechecked == 75
    assert stats.due_left == 0
    assert db.count_due_checks(iso(NOW)) == 0
    db.close()


def test_backlog_caps_new_pools_and_skips_scoring(tmp_path):
    db = Database(tmp_path / "radar.db")
    _seed_due_checks(db, 50, NOW - timedelta(minutes=5))
    client = RecordingClient({"data": [_pool_item(i) for i in range(20)]})
    # Zero recheck budget: nothing gets rechecked, so the backlog stays.
    stats = run_cycle(
        db,
        client,
        now=NOW,
        solana_reader=lambda _a: None,
        recheck_budget=0,
        new_pool_cap_when_behind=5,
    )
    assert stats.rechecked == 0
    assert stats.due_left == 50
    assert stats.discovered == 5
    assert stats.skipped_new == 15
    assert stats.scored == 0
    assert "info" not in _names(client.calls)
    db.close()


def test_not_behind_stores_every_new_pool(tmp_path):
    db = Database(tmp_path / "radar.db")
    client = RecordingClient({"data": [_pool_item(i) for i in range(20)]})
    stats = run_cycle(db, client, now=NOW, solana_reader=lambda _a: None, new_pool_cap_when_behind=5)
    assert stats.discovered == 20
    assert stats.skipped_new == 0
    db.close()


def test_recheck_records_actual_snapshot_time_as_lag(tmp_path):
    db = Database(tmp_path / "radar.db")
    due = NOW - timedelta(minutes=3)
    _seed_due_checks(db, 1, due)
    client = RecordingClient({"data": []})
    ticks = iter([NOW, NOW, NOW + timedelta(seconds=40), NOW + timedelta(seconds=41), NOW + timedelta(seconds=42)])
    last = {"t": NOW}

    def clock():
        try:
            last["t"] = next(ticks)
        except StopIteration:
            pass
        return last["t"]

    run_cycle(db, client, clock=clock, solana_reader=lambda _a: None, ohlcv_budget=0)
    row = db.list_pools()[0]["checks"]["1h"]
    assert row["status"] == "alive"
    assert row["checked_at"] == iso(NOW + timedelta(seconds=40))
    assert row["lag_seconds"] == 220
    db.close()


def test_fixture_payload_still_parses():
    payload = json.loads((FIXTURES / "new_pools_page.json").read_text())
    assert payload["data"]
