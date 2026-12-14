from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

KEYLESS_BASE = "https://api.geckoterminal.com/api/v2"
DEMO_BASE = "https://api.coingecko.com/api/v3/onchain"
PRO_BASE = "https://pro-api.coingecko.com/api/v3/onchain"
DEFAULT_SOLANA_RPC = "https://api.mainnet-beta.solana.com"
USER_AGENT = "solana-pool-radar/1.0"


@dataclass
class Settings:
    mode: str
    base_url: str
    api_key_header: str | None
    api_key: str | None
    db_path: Path
    host: str
    port: int
    solana_rpc_url: str | None
    heartbeat_path: Path = ROOT / "data" / "heartbeat"
    ignored_demo: bool = False
    network: str = "solana"

    def __repr__(self) -> str:
        return (
            f"Settings(mode={self.mode!r}, base_url={self.base_url!r}, "
            f"port={self.port}, key_set={bool(self.api_key)}, "
            f"solana_rpc={bool(self.solana_rpc_url)})"
        )

    @property
    def accept_header(self) -> str:
        if self.mode == "keyless":
            return "application/json;version=20230203"
        return "application/json"

    def request_headers(self) -> dict[str, str]:
        headers = {"Accept": self.accept_header, "User-Agent": USER_AGENT}
        if self.api_key and self.api_key_header:
            headers[self.api_key_header] = self.api_key
        return headers

    @property
    def pace(self) -> tuple[int, float]:
        """Return (calls_per_minute, min_interval_seconds). Conservative client-side caps."""
        if self.mode == "keyless":
            # Published keyless guidance is about 30/minute. Stay well under that.
            return 12, 5.0
        if self.mode == "demo":
            return 20, 1.5
        return 60, 0.35


def _clean(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def _rpc_url() -> str | None:
    raw = os.environ.get("SOLANA_RPC_URL", "").strip()
    if raw.lower() in {"off", "0", "false", "disabled"}:
        return None
    return raw or DEFAULT_SOLANA_RPC


def from_env() -> Settings:
    pro = _clean("COINGECKO_API_KEY")
    demo = _clean("COINGECKO_DEMO_API_KEY")
    if pro:
        mode, base, header, key = "pro", PRO_BASE, "x-cg-pro-api-key", pro
    elif demo:
        mode, base, header, key = "demo", DEMO_BASE, "x-cg-demo-api-key", demo
    else:
        mode, base, header, key = "keyless", KEYLESS_BASE, None, None
    db_raw = os.environ.get("RADAR_DB", "").strip()
    port_raw = os.environ.get("RADAR_PORT", "").strip() or "8741"
    return Settings(
        mode=mode,
        base_url=base,
        api_key_header=header,
        api_key=key,
        db_path=Path(db_raw) if db_raw else ROOT / "data" / "radar.db",
        host=os.environ.get("RADAR_HOST", "").strip() or "127.0.0.1",
        port=int(port_raw),
        solana_rpc_url=_rpc_url(),
        heartbeat_path=(
            Path(os.environ["RADAR_HEARTBEAT"].strip())
            if os.environ.get("RADAR_HEARTBEAT", "").strip()
            else (Path(db_raw) if db_raw else ROOT / "data" / "radar.db").parent / "heartbeat"
        ),
        ignored_demo=bool(pro and demo),
    )
