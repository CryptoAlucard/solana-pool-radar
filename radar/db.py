from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from radar.timeutil import iso, utcnow


def _dumps(value) -> str | None:
    if value is None:
        return None
    return json.dumps(value, separators=(",", ":"))


def _loads(value, default):
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


SCHEMA = """
CREATE TABLE IF NOT EXISTS pools (
    pool_address TEXT PRIMARY KEY,
    network TEXT NOT NULL,
    source TEXT NOT NULL,
    name TEXT,
    dex TEXT,
    base_token_address TEXT,
    base_token_symbol TEXT,
    base_token_name TEXT,
    quote_token_address TEXT,
    quote_token_symbol TEXT,
    pool_created_at TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    initial_liquidity_usd REAL,
    initial_price_usd REAL,
    initial_volume_h1_usd REAL,
    price_change_h1 REAL,
    fdv_usd REAL,
    initial_unique_traders INTEGER,
    initial_buys INTEGER,
    initial_sells INTEGER,
    initial_buyers INTEGER,
    initial_sellers INTEGER,
    activity_window TEXT,
    gt_score REAL,
    gt_score_details_json TEXT,
    holders_count INTEGER,
    holders_source TEXT,
    top10_holder_pct REAL,
    top_holder_pct REAL,
    dev_holder_pct REAL,
    dev_address TEXT,
    mint_authority TEXT,
    freeze_authority TEXT,
    mint_source TEXT,
    freeze_source TEXT,
    is_honeypot TEXT,
    is_nsfw INTEGER NOT NULL DEFAULT 0,
    image_url TEXT,
    launchpad_json TEXT,
    risk_score INTEGER,
    risk_band TEXT,
    flags_json TEXT,
    reasons_json TEXT,
    score_finalized INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS checks (
    pool_address TEXT NOT NULL,
    checkpoint TEXT NOT NULL,
    due_at TEXT NOT NULL,
    checked_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    liquidity_usd REAL,
    price_usd REAL,
    spot_price_usd REAL,
    volume_h1_usd REAL,
    ohlcv_close_usd REAL,
    ohlcv_low_usd REAL,
    price_change_pct REAL,
    liquidity_change_pct REAL,
    volume_change_pct REAL,
    lag_seconds INTEGER,
    note TEXT,
    PRIMARY KEY (pool_address, checkpoint)
);

CREATE TABLE IF NOT EXISTS token_cache (
    token_address TEXT PRIMARY KEY,
    facts_json TEXT,
    fetched_at TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_status INTEGER,
    rpc_mint_enabled INTEGER,
    rpc_freeze_enabled INTEGER,
    rpc_program TEXT,
    rpc_checked_at TEXT
);

CREATE TABLE IF NOT EXISTS collector_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    api_mode TEXT,
    phase TEXT,
    detail TEXT,
    last_cycle_at TEXT,
    last_success_at TEXT,
    last_error TEXT,
    last_error_at TEXT,
    cycles INTEGER NOT NULL DEFAULT 0,
    requests_total INTEGER NOT NULL DEFAULT 0,
    pro_blocked INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS collector_gaps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    gap_seconds INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pools_seen ON pools(first_seen_at);
CREATE INDEX IF NOT EXISTS idx_pools_unscored ON pools(score_finalized, first_seen_at);
CREATE INDEX IF NOT EXISTS idx_checks_due ON checks(status, due_at);
"""


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        self._conn.execute(
            "INSERT OR IGNORE INTO collector_state (id, cycles, requests_total, pro_blocked) VALUES (1, 0, 0, 0)"
        )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def insert_new_pool(self, row: dict, checks: list[tuple[str, str]]) -> bool:
        with self._lock:
            existing = self._conn.execute(
                "SELECT 1 FROM pools WHERE pool_address = ?",
                (row["pool_address"],),
            ).fetchone()
            if existing:
                self._conn.execute(
                    "UPDATE pools SET last_seen_at = ? WHERE pool_address = ?",
                    (row["last_seen_at"], row["pool_address"]),
                )
                self._conn.commit()
                return False
            columns = list(row)
            placeholders = ",".join("?" for _ in columns)
            self._conn.execute(
                f"INSERT INTO pools ({','.join(columns)}) VALUES ({placeholders})",
                [row[column] for column in columns],
            )
            self._conn.executemany(
                "INSERT OR IGNORE INTO checks (pool_address, checkpoint, due_at, status) VALUES (?, ?, ?, 'pending')",
                [(row["pool_address"], name, due) for name, due in checks],
            )
            self._conn.commit()
            return True

    def pool_exists(self, pool_address: str) -> bool:
        with self._lock:
            return (
                self._conn.execute(
                    "SELECT 1 FROM pools WHERE pool_address = ?", (pool_address,)
                ).fetchone()
                is not None
            )

    def unscored_pools(self) -> list[sqlite3.Row]:
        with self._lock:
            return list(
                self._conn.execute(
                    """
                    SELECT * FROM pools
                    WHERE score_finalized = 0
                    ORDER BY first_seen_at ASC
                    """
                )
            )

    def token_cache(self, address: str) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM token_cache WHERE token_address = ?",
                (address,),
            ).fetchone()

    def save_token_facts(self, address: str, facts: dict | None, status: int | None, attempts: int) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO token_cache (token_address, facts_json, fetched_at, attempts, last_status)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(token_address) DO UPDATE SET
                    facts_json = excluded.facts_json,
                    fetched_at = excluded.fetched_at,
                    attempts = excluded.attempts,
                    last_status = excluded.last_status
                """,
                (address, _dumps(facts), iso(utcnow()), attempts, status),
            )
            self._conn.commit()

    def save_token_rpc(self, address: str, enabled_mint: int | None, enabled_freeze: int | None, program: str | None) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO token_cache (
                    token_address, attempts, rpc_mint_enabled, rpc_freeze_enabled, rpc_program, rpc_checked_at
                ) VALUES (?, 0, ?, ?, ?, ?)
                ON CONFLICT(token_address) DO UPDATE SET
                    rpc_mint_enabled = excluded.rpc_mint_enabled,
                    rpc_freeze_enabled = excluded.rpc_freeze_enabled,
                    rpc_program = excluded.rpc_program,
                    rpc_checked_at = excluded.rpc_checked_at
                """,
                (address, enabled_mint, enabled_freeze, program, iso(utcnow())),
            )
            self._conn.commit()

    def save_score(self, pool_address: str, fields: dict) -> None:
        assignments = ",".join(f"{column} = ?" for column in fields)
        with self._lock:
            self._conn.execute(
                f"UPDATE pools SET {assignments} WHERE pool_address = ? AND score_finalized = 0",
                [*fields.values(), pool_address],
            )
            self._conn.commit()

    def due_checks(self, now_iso: str, limit: int) -> list[sqlite3.Row]:
        with self._lock:
            return list(
                self._conn.execute(
                    """
                    SELECT c.pool_address, c.checkpoint, c.due_at,
                           p.source, p.initial_liquidity_usd, p.initial_price_usd,
                           p.initial_volume_h1_usd, p.base_token_address, p.name
                    FROM checks c
                    JOIN pools p ON p.pool_address = c.pool_address
                    WHERE c.status = 'pending' AND c.due_at <= ?
                    ORDER BY c.due_at,
                        CASE p.source
                            WHEN 'new_pools' THEN 0
                            WHEN 'megafilter' THEN 1
                            ELSE 2
                        END
                    LIMIT ?
                    """,
                    (now_iso, limit),
                )
            )

    def count_due_checks(self, now_iso: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM checks WHERE status = 'pending' AND due_at <= ?",
                (now_iso,),
            ).fetchone()
        return int(row[0]) if row else 0

    def record_gap(self, started_at: str, ended_at: str, gap_seconds: int) -> None:
        """Remember a stretch with no collector cycles (process down or machine paused)."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO collector_gaps (started_at, ended_at, gap_seconds) VALUES (?, ?, ?)",
                (started_at, ended_at, int(gap_seconds)),
            )
            self._conn.commit()

    def gaps(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT started_at, ended_at, gap_seconds FROM collector_gaps ORDER BY started_at"
            ).fetchall()
        return [dict(row) for row in rows]

    def complete_check(self, pool_address: str, checkpoint: str, fields: dict) -> None:
        assignments = ",".join(f"{column} = ?" for column in fields)
        with self._lock:
            self._conn.execute(
                f"""
                UPDATE checks SET {assignments}
                WHERE pool_address = ? AND checkpoint = ? AND status = 'pending'
                """,
                [*fields.values(), pool_address, checkpoint],
            )
            self._conn.commit()

    def pool_summaries(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT pool_address, source, risk_score, score_finalized, flags_json, initial_liquidity_usd
                FROM pools
                """
            )
            return [
                {
                    "pool_address": row["pool_address"],
                    "source": row["source"],
                    "risk_score": row["risk_score"],
                    "score_finalized": bool(row["score_finalized"]),
                    "flags": _loads(row["flags_json"], []),
                    "initial_liquidity_usd": row["initial_liquidity_usd"],
                }
                for row in rows
            ]

    def check_rows(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT pool_address, checkpoint, status FROM checks")
            return [
                {"pool_address": row["pool_address"], "checkpoint": row["checkpoint"], "status": row["status"]}
                for row in rows
            ]

    def list_pools(self, limit: int = 300) -> list[dict]:
        with self._lock:
            pools = list(
                self._conn.execute(
                    "SELECT * FROM pools ORDER BY first_seen_at DESC LIMIT ?",
                    (limit,),
                )
            )
            if not pools:
                return []
            addresses = [row["pool_address"] for row in pools]
            placeholders = ",".join("?" for _ in addresses)
            checks = list(
                self._conn.execute(
                    f"SELECT * FROM checks WHERE pool_address IN ({placeholders})",
                    addresses,
                )
            )
        grouped: dict[str, dict] = {}
        for check in checks:
            grouped.setdefault(check["pool_address"], {})[check["checkpoint"]] = _check_api(check)
        return [_pool_api(row, grouped.get(row["pool_address"], {})) for row in pools]

    def state(self) -> dict:
        with self._lock:
            row = self._conn.execute("SELECT * FROM collector_state WHERE id = 1").fetchone()
        if row is None:
            return {}
        return {
            "api_mode": row["api_mode"],
            "phase": row["phase"],
            "detail": row["detail"],
            "last_cycle_at": row["last_cycle_at"],
            "last_success_at": row["last_success_at"],
            "last_error": row["last_error"],
            "last_error_at": row["last_error_at"],
            "cycles": row["cycles"],
            "requests_total": row["requests_total"],
            "pro_blocked": bool(row["pro_blocked"]),
        }

    def finish_cycle(
        self,
        *,
        detail: str,
        requests_total: int,
        api_mode: str,
        pro_blocked: bool,
        error: str | None,
        phase: str = "idle",
    ) -> None:
        now = iso(utcnow())
        with self._lock:
            current = self._conn.execute("SELECT cycles, last_success_at, last_error, last_error_at FROM collector_state WHERE id = 1").fetchone()
            cycles = (current["cycles"] if current else 0) + 1
            if error:
                last_error, last_error_at = error, now
                last_success = current["last_success_at"] if current else None
            else:
                last_error, last_error_at = None, None
                last_success = now
            self._conn.execute(
                """
                UPDATE collector_state SET
                    api_mode = ?, phase = ?, detail = ?, last_cycle_at = ?, last_success_at = ?,
                    last_error = ?, last_error_at = ?, cycles = ?, requests_total = ?, pro_blocked = ?
                WHERE id = 1
                """,
                (
                    api_mode,
                    phase,
                    detail,
                    now,
                    last_success,
                    last_error,
                    last_error_at,
                    cycles,
                    requests_total,
                    1 if pro_blocked else 0,
                ),
            )
            self._conn.commit()

    def set_phase(self, phase: str, detail: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE collector_state SET phase = ?, detail = ? WHERE id = 1",
                (phase, detail),
            )
            self._conn.commit()

    def cycle_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT cycles FROM collector_state WHERE id = 1").fetchone()
        return int(row["cycles"]) if row else 0


def _check_api(row: sqlite3.Row) -> dict:
    return {
        "checkpoint": row["checkpoint"],
        "due_at": row["due_at"],
        "checked_at": row["checked_at"],
        "status": row["status"],
        "liquidity_usd": row["liquidity_usd"],
        "price_usd": row["price_usd"],
        "spot_price_usd": row["spot_price_usd"],
        "volume_h1_usd": row["volume_h1_usd"],
        "ohlcv_close_usd": row["ohlcv_close_usd"],
        "ohlcv_low_usd": row["ohlcv_low_usd"],
        "price_change_pct": row["price_change_pct"],
        "liquidity_change_pct": row["liquidity_change_pct"],
        "volume_change_pct": row["volume_change_pct"],
        "lag_seconds": row["lag_seconds"],
        "note": row["note"],
    }


def _pool_api(row: sqlite3.Row, checks: dict) -> dict:
    honeypot = row["is_honeypot"]
    return {
        "pool_address": row["pool_address"],
        "network": row["network"],
        "source": row["source"],
        "name": row["name"],
        "dex": row["dex"],
        "base_token_address": row["base_token_address"],
        "base_token_symbol": row["base_token_symbol"],
        "base_token_name": row["base_token_name"],
        "quote_token_address": row["quote_token_address"],
        "quote_token_symbol": row["quote_token_symbol"],
        "pool_created_at": row["pool_created_at"],
        "first_seen_at": row["first_seen_at"],
        "last_seen_at": row["last_seen_at"],
        "initial_liquidity_usd": row["initial_liquidity_usd"],
        "initial_price_usd": row["initial_price_usd"],
        "initial_volume_h1_usd": row["initial_volume_h1_usd"],
        "price_change_h1": row["price_change_h1"],
        "fdv_usd": row["fdv_usd"],
        "initial_unique_traders": row["initial_unique_traders"],
        "initial_buys": row["initial_buys"],
        "initial_sells": row["initial_sells"],
        "initial_buyers": row["initial_buyers"],
        "initial_sellers": row["initial_sellers"],
        "activity_window": row["activity_window"],
        "gt_score": row["gt_score"],
        "gt_score_details": _loads(row["gt_score_details_json"], {}),
        "holders_count": row["holders_count"],
        "holders_source": row["holders_source"],
        "top10_holder_pct": row["top10_holder_pct"],
        "top_holder_pct": row["top_holder_pct"],
        "dev_holder_pct": row["dev_holder_pct"],
        "dev_address": row["dev_address"],
        "mint_authority": row["mint_authority"],
        "freeze_authority": row["freeze_authority"],
        "mint_source": row["mint_source"],
        "freeze_source": row["freeze_source"],
        "is_honeypot": honeypot,
        "is_nsfw": bool(row["is_nsfw"]),
        "image_url": row["image_url"],
        "launchpad": _loads(row["launchpad_json"], None),
        "risk_score": row["risk_score"],
        "risk_band": row["risk_band"],
        "flags": _loads(row["flags_json"], []),
        "reasons": _loads(row["reasons_json"], []),
        "score_finalized": bool(row["score_finalized"]),
        "checks": checks,
    }
