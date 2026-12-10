from __future__ import annotations

import json
import logging
from collections import defaultdict
import random
import time
from dataclasses import dataclass
from datetime import timedelta

from radar.client import ApiError, OnchainClient
from radar.db import Database, _dumps
from radar.parse import (
    ParsedPool,
    TokenFacts,
    parse_holders_chart,
    parse_ohlcv,
    parse_pool_list,
    parse_snapshots,
    parse_token_info,
    parse_top_holders,
)
from radar.scoring import ScoreInput, score_pool
from radar.solana_mint import merge_authority
from radar.survival import CHECKPOINTS, OHLCV_PLAN, evaluate_checkpoint, select_ohlcv_close
from radar.timeutil import iso, parse_iso, unix_seconds, utcnow
from radar.values import normalize_honeypot

log = logging.getLogger("radar.collector")

TOKEN_INFO_BUDGET = 6
# pools/multi accepts up to 30 addresses per call.
MULTI_BATCH = 30
# Upper bound on rechecks per cycle; the time budget below usually binds first.
RECHECK_BUDGET = 600
# Wall-clock seconds a cycle may spend on rechecks before moving on.
RECHECK_TIME_BUDGET = 45.0
# Per-pool OHLCV calls are the expensive part of a recheck. They are spent on the
# most overdue checks first, and never while other checks are already late.
OHLCV_BUDGET = 30
RPC_BUDGET = 5
# When rechecks are overdue, new pools are sampled down to this many per cycle so
# the backlog does not grow faster than it can be cleared.
NEW_POOL_CAP_WHEN_BEHIND = 5
# A cycle that starts this long after the previous one ended is logged as a gap.
GAP_LOG_SECONDS = 120


@dataclass
class CycleStats:
    discovered: int = 0
    skipped_new: int = 0
    scored: int = 0
    rechecked: int = 0
    ohlcv_calls: int = 0
    errors: int = 0
    max_lag_seconds: int = 0
    due_left: int = 0


def _insert_row(pool: ParsedPool, source: str, seen_at: str) -> dict:
    return {
        "pool_address": pool.pool_address,
        "network": pool.network,
        "source": source,
        "name": pool.name,
        "dex": pool.dex,
        "base_token_address": pool.base_token_address,
        "base_token_symbol": pool.base_token_symbol,
        "base_token_name": pool.base_token_name,
        "quote_token_address": pool.quote_token_address,
        "quote_token_symbol": pool.quote_token_symbol,
        "pool_created_at": pool.pool_created_at,
        "first_seen_at": seen_at,
        "last_seen_at": seen_at,
        "initial_liquidity_usd": pool.liquidity_usd,
        "initial_price_usd": pool.price_usd,
        "initial_volume_h1_usd": pool.volume_h1_usd,
        "price_change_h1": pool.price_change_h1,
        "fdv_usd": pool.fdv_usd,
        "initial_unique_traders": pool.unique_traders,
        "initial_buys": pool.buys,
        "initial_sells": pool.sells,
        "initial_buyers": pool.buyers,
        "initial_sellers": pool.sellers,
        "activity_window": pool.activity_window,
    }


def ingest(db: Database, payload: dict, source: str, now, *, limit: int | None = None) -> tuple[int, int]:
    """Store new pools from a list payload. Returns (added, skipped_by_limit).

    When limit is set and more unknown pools are in the payload, a random sample
    of that size is stored, so the tracked cohort stays an unbiased sample.
    """
    seen_at = iso(now)
    parsed = parse_pool_list(payload)
    skipped = 0
    if limit is not None:
        fresh = [pool for pool in parsed if not db.pool_exists(pool.pool_address)]
        if len(fresh) > limit:
            chosen = {pool.pool_address for pool in random.sample(fresh, max(limit, 0))}
            skipped = len(fresh) - len(chosen)
            fresh_ids = {id(pool) for pool in fresh}
            parsed = [
                pool for pool in parsed if id(pool) not in fresh_ids or pool.pool_address in chosen
            ]
    added = 0
    for pool in parsed:
        checks = [
            (name, iso(now + timedelta(seconds=seconds)))
            for name, seconds in CHECKPOINTS.items()
        ]
        if db.insert_new_pool(_insert_row(pool, source, seen_at), checks):
            added += 1
    return added, skipped


def _load_facts(db: Database, client: OnchainClient, address: str) -> tuple[TokenFacts | None, bool]:
    """Return facts and whether this call spent a token-info request."""
    cache = db.token_cache(address)
    if cache and cache["facts_json"]:
        facts = TokenFacts.from_dict(json.loads(cache["facts_json"]))
        if facts is not None:
            return facts, False
    attempts = int(cache["attempts"]) if cache else 0
    try:
        payload = client.token_info(address)
    except ApiError as err:
        log.info("token info %s", err)
        if err.status == 404:
            attempts += 1
        db.save_token_facts(address, None, err.status, attempts)
        if attempts >= 2:
            return TokenFacts(), True
        return None, True
    facts = parse_token_info(payload) or TokenFacts()
    db.save_token_facts(address, facts.as_dict(), 200, 0)
    return facts, True


def _enrich_pro(client: OnchainClient, address: str, facts: TokenFacts) -> None:
    if not client.supports_pro:
        return
    if facts.top_holder_pct is None or facts.dev_holder_pct is None:
        top, labeled = parse_top_holders(client.top_holders(address))
        if facts.top_holder_pct is None:
            facts.top_holder_pct = top
        if facts.dev_holder_pct is None:
            facts.labeled_dev_pct = labeled
    if facts.holders_count is None:
        count = parse_holders_chart(client.holders_chart(address))
        if count is not None:
            facts.holders_count = count
            facts.holders_source = "holders_chart"


def _rpc_flags(db: Database, reader, address: str, budget: list[int]) -> tuple[bool | None, bool | None]:
    cache = db.token_cache(address)
    if cache and cache["rpc_checked_at"]:
        mint = None if cache["rpc_mint_enabled"] is None else bool(cache["rpc_mint_enabled"])
        freeze = None if cache["rpc_freeze_enabled"] is None else bool(cache["rpc_freeze_enabled"])
        return mint, freeze
    if reader is None or budget[0] <= 0:
        return None, None
    budget[0] -= 1
    try:
        mint_read = reader(address)
    except Exception as exc:
        log.warning("solana mint read failed (%s)", type(exc).__name__)
        mint_read = None
    if mint_read is None:
        db.save_token_rpc(address, None, None, None)
        return None, None
    db.save_token_rpc(
        address,
        int(mint_read.mint_authority_enabled),
        int(mint_read.freeze_authority_enabled),
        mint_read.program,
    )
    return mint_read.mint_authority_enabled, mint_read.freeze_authority_enabled


def _score_pools(db: Database, client: OnchainClient, rows: list, facts: TokenFacts, rpc_mint, rpc_freeze) -> int:
    dev = facts.dev_holder_pct if facts.dev_holder_pct is not None else facts.labeled_dev_pct
    mint_state, mint_source = merge_authority(facts.mint_authority, rpc_mint)
    freeze_state, freeze_source = merge_authority(facts.freeze_authority, rpc_freeze)
    saved = 0
    for row in rows:
        result = score_pool(
            ScoreInput(
                liquidity_usd=row["initial_liquidity_usd"],
                unique_traders=row["initial_unique_traders"],
                buys=row["initial_buys"],
                sells=row["initial_sells"],
                buyers=row["initial_buyers"],
                sellers=row["initial_sellers"],
                activity_window=row["activity_window"] or "h1",
                gt_score=facts.gt_score,
                mint_authority=mint_state if mint_state != "unknown" else None,
                freeze_authority=freeze_state if freeze_state != "unknown" else None,
                is_honeypot=facts.is_honeypot,
                holders_count=facts.holders_count,
                top10_holder_pct=facts.top10_holder_pct,
                dev_holder_pct=dev,
                top_holder_pct=facts.top_holder_pct,
                dex=row["dex"],
                launchpad=facts.launchpad,
            )
        )
        if mint_source == "disagreement":
            for reason in result.reasons:
                if reason.code == "mint_authority":
                    reason.detail += " GeckoTerminal and the Solana mint account disagree; scored as enabled."
        if freeze_source == "disagreement":
            for reason in result.reasons:
                if reason.code == "freeze_authority":
                    reason.detail += " GeckoTerminal and the Solana mint account disagree; scored as enabled."
        db.save_score(
            row["pool_address"],
            {
                "base_token_symbol": facts.symbol or row["base_token_symbol"],
                "base_token_name": facts.name or row["base_token_name"],
                "gt_score": facts.gt_score,
                "gt_score_details_json": _dumps(facts.gt_score_details or {}),
                "holders_count": facts.holders_count,
                "holders_source": facts.holders_source,
                "top10_holder_pct": facts.top10_holder_pct,
                "top_holder_pct": facts.top_holder_pct,
                "dev_holder_pct": dev,
                "dev_address": facts.dev_address,
                "mint_authority": mint_state,
                "freeze_authority": freeze_state,
                "mint_source": mint_source,
                "freeze_source": freeze_source,
                "is_honeypot": normalize_honeypot(facts.is_honeypot),
                "is_nsfw": 1 if facts.is_nsfw else 0,
                "image_url": facts.image_url,
                "launchpad_json": _dumps(facts.launchpad),
                "risk_score": result.score,
                "risk_band": result.band,
                "flags_json": _dumps(result.flags),
                "reasons_json": _dumps([reason.as_dict() for reason in result.reasons]),
                "score_finalized": 1,
            },
        )
        saved += 1
    return saved


def score_pending(db: Database, client: OnchainClient, reader, *, budget: int, rpc_budget: int) -> int:
    rows = db.unscored_pools()
    groups: dict[str, list] = defaultdict(list)
    for row in rows:
        groups[row["base_token_address"]].append(row)
    ordered = sorted(groups.values(), key=lambda items: items[0]["first_seen_at"])
    scored = 0
    rpc_left = [rpc_budget]
    info_left = budget
    for group in ordered:
        address = group[0]["base_token_address"]
        cache = db.token_cache(address)
        has_facts = bool(cache and cache["facts_json"])
        if not has_facts and info_left <= 0:
            continue
        facts, spent = _load_facts(db, client, address)
        if spent:
            info_left -= 1
        if facts is None:
            cache = db.token_cache(address)
            if cache and cache["last_status"] == 429:
                log.info("stopping token info for this cycle after a rate limit")
                break
            continue
        _enrich_pro(client, address, facts)
        rpc_mint, rpc_freeze = _rpc_flags(db, reader, address, rpc_left)
        scored += _score_pools(db, client, group, facts, rpc_mint, rpc_freeze)
    return scored


def _snapshot_price(snapshot, subject: str | None) -> float | None:
    if snapshot is None:
        return None
    if snapshot.base_token_address and subject and snapshot.base_token_address != subject:
        return snapshot.quote_price_usd
    return snapshot.base_price_usd


def recheck_due(
    db: Database,
    client: OnchainClient,
    now,
    *,
    budget: int,
    ohlcv_budget: int,
    clock=utcnow,
) -> tuple[int, int, int]:
    """Recheck one batch of up to MULTI_BATCH due checks.

    Returns (completed, ohlcv_calls, max_lag_seconds). checked_at and lag are
    taken from the clock right after the pools/multi snapshot arrives, so the
    recorded lateness is the real lateness of the liquidity reading.
    """
    due = db.due_checks(iso(now), min(budget, MULTI_BATCH))
    if not due:
        return 0, 0, 0
    addresses: list[str] = []
    for row in due:
        if row["pool_address"] not in addresses:
            addresses.append(row["pool_address"])
    try:
        payload = client.pools_multi(addresses)
    except ApiError as err:
        log.info("pool recheck batch failed: %s", err)
        return 0, 0, 0
    snapshot_at = clock()
    snapshots = {item.pool_address: item for item in parse_snapshots(payload)}
    done = 0
    max_lag = 0
    pending_rows = []
    for row in due:
        snapshot = snapshots.get(row["pool_address"])
        plan = OHLCV_PLAN[row["checkpoint"]]
        due_at = parse_iso(row["due_at"])
        lag = max(int((snapshot_at - due_at).total_seconds()), 0)
        max_lag = max(max_lag, lag)
        spot_price = _snapshot_price(snapshot, row["base_token_address"])
        pending_rows.append((row, plan, due_at, lag, spot_price, snapshot))
    # Spend the OHLCV budget on the checks read closest to their due time first,
    # because a late reading is not the price at the checkpoint anyway.
    order = sorted(range(len(pending_rows)), key=lambda i: pending_rows[i][3])
    ohlcv_left = ohlcv_budget
    ohlcv_calls = 0
    ohlcv_results: dict[int, tuple] = {}
    for i in order:
        if ohlcv_left <= 0:
            break
        row, plan, due_at, lag, *_ = pending_rows[i]
        ohlcv_left -= 1
        ohlcv_calls += 1
        try:
            raw = client.pool_ohlcv(
                row["pool_address"],
                timeframe=plan["timeframe"],
                aggregate=plan["aggregate"],
                limit=plan["limit"],
                before_timestamp=unix_seconds(due_at),
            )
            ohlcv_results[i] = select_ohlcv_close(
                parse_ohlcv(raw),
                unix_seconds(due_at),
                plan["bucket"],
            )
        except ApiError as err:
            log.info("ohlcv skipped: %s", err)
    for i, (row, plan, due_at, lag, spot_price, snapshot) in enumerate(pending_rows):
        ohlcv_close, ohlcv_low = ohlcv_results.get(i, (None, None))
        outcome = evaluate_checkpoint(
            initial_liquidity=row["initial_liquidity_usd"],
            initial_price=row["initial_price_usd"],
            initial_volume=row["initial_volume_h1_usd"],
            spot_liquidity=None if snapshot is None else snapshot.liquidity_usd,
            spot_price=spot_price,
            spot_volume=None if snapshot is None else snapshot.volume_h1_usd,
            ohlcv_close=ohlcv_close,
            ohlcv_low=ohlcv_low,
            lag_seconds=lag,
        )
        db.complete_check(
            row["pool_address"],
            row["checkpoint"],
            {
                "checked_at": iso(snapshot_at),
                "status": outcome.status,
                "liquidity_usd": outcome.liquidity_used,
                "price_usd": outcome.price_used,
                "spot_price_usd": outcome.spot_price,
                "volume_h1_usd": outcome.volume_used,
                "ohlcv_close_usd": outcome.ohlcv_close,
                "ohlcv_low_usd": outcome.ohlcv_low,
                "price_change_pct": outcome.price_change_pct,
                "liquidity_change_pct": outcome.liquidity_change_pct,
                "volume_change_pct": outcome.volume_change_pct,
                "lag_seconds": lag,
                "note": outcome.note,
            },
        )
        done += 1
    return done, ohlcv_calls, max_lag


def recheck_all_due(
    db: Database,
    client: OnchainClient,
    *,
    budget: int,
    ohlcv_budget: int,
    time_budget: float,
    clock=utcnow,
    monotonic=time.monotonic,
    heartbeat=None,
) -> tuple[int, int, int]:
    """Drain due rechecks in batches of up to MULTI_BATCH, oldest due first.

    Stops when nothing is due, the check budget or the time budget is spent, or
    a batch makes no progress (for example the API failed).
    """
    started = monotonic()
    total = 0
    ohlcv_total = 0
    max_lag = 0
    while total < budget:
        if monotonic() - started >= time_budget:
            break
        now = clock()
        done, ohlcv_calls, lag = recheck_due(
            db,
            client,
            now,
            budget=budget - total,
            ohlcv_budget=max(ohlcv_budget - ohlcv_total, 0),
            clock=clock,
        )
        if heartbeat:
            heartbeat()
        if done == 0:
            break
        total += done
        ohlcv_total += ohlcv_calls
        max_lag = max(max_lag, lag)
    return total, ohlcv_total, max_lag


def run_cycle(
    db: Database,
    client: OnchainClient,
    *,
    now=None,
    solana_reader=None,
    token_info_budget: int = TOKEN_INFO_BUDGET,
    recheck_budget: int = RECHECK_BUDGET,
    ohlcv_budget: int = OHLCV_BUDGET,
    rpc_budget: int = RPC_BUDGET,
    recheck_time_budget: float = RECHECK_TIME_BUDGET,
    new_pool_cap_when_behind: int = NEW_POOL_CAP_WHEN_BEHIND,
    heartbeat=None,
    clock=None,
) -> CycleStats:
    """One collector cycle.

    Order: due rechecks first (batched, oldest due first), then discovery of new
    pools, then scoring. If rechecks are still overdue after the recheck phase,
    discovery stores only a random sample of new pools and scoring is skipped,
    so rechecks keep priority in the next cycle.
    """
    if clock is None:
        fixed = now
        clock = (lambda: fixed) if fixed is not None else utcnow
    now = clock()
    stats = CycleStats()
    cycle_error = None
    try:
        db.set_phase("rechecking", "Comparing due pools with their first sighting")
        stats.rechecked, stats.ohlcv_calls, stats.max_lag_seconds = recheck_all_due(
            db,
            client,
            budget=recheck_budget,
            ohlcv_budget=ohlcv_budget,
            time_budget=recheck_time_budget,
            clock=clock,
            heartbeat=heartbeat,
        )
        behind = db.count_due_checks(iso(clock()))
        stats.due_left = behind

        db.set_phase("discovering", "Reading new Solana pools")
        limit = new_pool_cap_when_behind if behind else None
        for page in (1, 2):
            try:
                added, skipped = ingest(db, client.new_pools(page), "new_pools", clock(), limit=limit)
                stats.discovered += added
                stats.skipped_new += skipped
                if limit is not None:
                    limit = max(limit - added, 0)
            except ApiError as err:
                stats.errors += 1
                cycle_error = f"new_pools page {page} failed (HTTP {err.status})"
                log.info("%s", cycle_error)
                break
        cycle_index = db.cycle_count()
        if cycle_index % 3 == 0:
            try:
                added, _ = ingest(db, client.trending_pools(), "trending", clock())
                stats.discovered += added
            except ApiError as err:
                stats.errors += 1
                log.info("trending pools skipped: %s", err)
        if client.supports_pro and cycle_index % 5 == 0:
            payload = client.megafilter_newest()
            if payload:
                added, _ = ingest(db, payload, "megafilter", clock())
                stats.discovered += added
        if heartbeat:
            heartbeat()

        if behind:
            log.info("skipping scoring this cycle: %s rechecks still due", behind)
        else:
            db.set_phase("scoring", "Reading token info for unscored pools")
            stats.scored = score_pending(
                db,
                client,
                solana_reader,
                budget=token_info_budget,
                rpc_budget=rpc_budget,
            )
    except Exception:
        stats.errors += 1
        cycle_error = cycle_error or "collector cycle failed"
        log.exception("collector cycle failed")
    finally:
        detail = (
            f"Cycle stored {stats.discovered} new pools, "
            f"scored {stats.scored}, rechecked {stats.rechecked}, "
            f"due left {stats.due_left}, max recheck lag {stats.max_lag_seconds}s, "
            f"ohlcv calls {stats.ohlcv_calls}, sampled out {stats.skipped_new}"
        )
        db.finish_cycle(
            detail=detail,
            requests_total=client.requests_made,
            api_mode=client.settings.mode,
            pro_blocked=client.pro_blocked,
            error=cycle_error,
        )
        log.info("%s", detail)
    return stats
