from pathlib import Path

from fastapi.testclient import TestClient

from radar.client import OnchainClient
from radar.config import Settings
from radar.db import Database
from radar.runtime import Runtime
import radar.runtime as runtime_module
from radar.server import create_app


def test_dashboard_and_snapshot(tmp_path):
    settings = Settings(
        mode="keyless",
        base_url="https://api.geckoterminal.com/api/v2",
        api_key_header=None,
        api_key=None,
        db_path=Path(tmp_path / "radar.db"),
        host="127.0.0.1",
        port=8741,
        solana_rpc_url=None,
    )
    db = Database(settings.db_path)
    runtime_module.CURRENT = Runtime(settings, db, OnchainClient(settings, min_interval=0, per_minute=1000))
    try:
        client = TestClient(create_app())
        page = client.get("/")
        assert page.status_code == 200
        assert "Solana Pool Radar" in page.text
        assert "Not financial advice" in page.text
        health = client.get("/api/health")
        assert health.json() == {"ok": True, "mode": "keyless"}
        snapshot = client.get("/api/snapshot").json()
        assert snapshot["api"]["mode"] == "keyless"
        assert snapshot["api"]["pro_endpoints"] == "off"
        assert snapshot["stats"]["new_pools"]["seen"] == 0
        assert snapshot["methodology"]["score"]["components"]
        assert "not financial advice" in snapshot["methodology"]["disclaimer"].lower()
    finally:
        runtime_module.CURRENT = None
        db.close()
