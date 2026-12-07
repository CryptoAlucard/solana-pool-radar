"""Survival classes for a pool revisited after it was first stored.

alive: liquidity is still above 30% of the first sighting, and price
       (when known) is above 10% of the first sighting.
dead: liquidity is at or below 30% and above 10% of the first sighting,
      and price has not fallen 90% or more.
rugged: liquidity is at or below 10% of the first sighting, or price is
        at or below 10% (a drop of 90% or more).
unknown: liquidity could not be compared, and price did not meet the
         rugged threshold.
"""

from __future__ import annotations

from dataclasses import dataclass

CHECKPOINTS = {"1h": 60 * 60, "24h": 24 * 60 * 60}

RUGGED_LIQ_RATIO = 0.10
DEAD_LIQ_RATIO = 0.30
RUGGED_PRICE_RATIO = 0.10
LATE_LAG_SECONDS = 20 * 60

OHLCV_PLAN = {
    "1h": {"timeframe": "minute", "aggregate": 5, "limit": 18, "bucket": 300},
    "24h": {"timeframe": "hour", "aggregate": 1, "limit": 8, "bucket": 3600},
}


def _positive(value: float | None) -> bool:
    return value is not None and value > 0


def _usable(value: float | None) -> float | None:
    if value is None or value < 0:
        return None
    return value


def change_pct(initial: float | None, current: float | None) -> float | None:
    if not _positive(initial) or current is None:
        return None
    return round((current - initial) / abs(initial) * 100, 2)


def classify(
    initial_liquidity: float | None,
    current_liquidity: float | None,
    initial_price: float | None,
    current_price: float | None,
) -> tuple[str, str]:
    notes: list[str] = []
    liq_ratio = None
    price_ratio = None
    current_liquidity = _usable(current_liquidity)
    current_price = _usable(current_price)
    if _positive(initial_liquidity) and current_liquidity is not None:
        liq_ratio = current_liquidity / initial_liquidity
    if _positive(initial_price) and current_price is not None:
        price_ratio = current_price / initial_price

    rugged = False
    dead = False
    if liq_ratio is not None and liq_ratio <= RUGGED_LIQ_RATIO:
        rugged = True
        notes.append(f"liquidity is at {liq_ratio * 100:.0f}% of the first sighting")
    elif liq_ratio is not None and liq_ratio <= DEAD_LIQ_RATIO:
        dead = True
        notes.append(f"liquidity is at {liq_ratio * 100:.0f}% of the first sighting")
    if price_ratio is not None and price_ratio <= RUGGED_PRICE_RATIO:
        rugged = True
        notes.append(f"price is at {price_ratio * 100:.0f}% of the first sighting")

    if rugged:
        return "rugged", "; ".join(notes)
    if dead:
        return "dead", "; ".join(notes)
    if liq_ratio is None:
        if price_ratio is None:
            return "unknown", "liquidity and price were missing at recheck"
        return "unknown", "liquidity was missing at recheck and price stayed above the rugged threshold"
    bits = [f"liquidity is at {liq_ratio * 100:.0f}% of the first sighting"]
    if price_ratio is not None:
        bits.append(f"price is at {price_ratio * 100:.0f}% of the first sighting")
    else:
        bits.append("price was missing")
    return "alive", "; ".join(bits)


def select_ohlcv_close(candles: list[list[float]], due_ts: int, bucket: int) -> tuple[float | None, float | None]:
    """Return (close, low) for the candle covering due_ts, else the latest earlier candle."""
    parsed: list[tuple[float, float, float, float]] = []
    for candle in candles:
        if len(candle) < 5:
            continue
        ts = float(candle[0])
        if ts > 10**12:
            ts = ts / 1000.0
        low = candle[3]
        close = candle[4]
        parsed.append((ts, close, low, candle[2] if len(candle) > 2 else close))
    if not parsed:
        return None, None
    covering = [item for item in parsed if item[0] <= due_ts < item[0] + bucket]
    if covering:
        chosen = max(covering, key=lambda item: item[0])
        return chosen[1], chosen[2]
    earlier = [item for item in parsed if item[0] <= due_ts]
    if not earlier:
        return None, None
    chosen = max(earlier, key=lambda item: item[0])
    return chosen[1], chosen[2]


@dataclass
class CheckpointResult:
    status: str
    note: str
    price_used: float | None
    liquidity_used: float | None
    volume_used: float | None
    price_change_pct: float | None
    liquidity_change_pct: float | None
    volume_change_pct: float | None
    ohlcv_close: float | None
    ohlcv_low: float | None
    spot_price: float | None


def evaluate_checkpoint(
    *,
    initial_liquidity: float | None,
    initial_price: float | None,
    initial_volume: float | None,
    spot_liquidity: float | None,
    spot_price: float | None,
    spot_volume: float | None,
    ohlcv_close: float | None,
    ohlcv_low: float | None,
    lag_seconds: int | None,
) -> CheckpointResult:
    spot_price = _usable(spot_price)
    ohlcv_close = _usable(ohlcv_close)
    ohlcv_low = _usable(ohlcv_low)
    spot_liquidity = _usable(spot_liquidity)
    price_used = ohlcv_close if ohlcv_close is not None else spot_price
    status, note = classify(initial_liquidity, spot_liquidity, initial_price, price_used)
    extra = [note]
    if ohlcv_close is not None:
        extra.append("Price is the OHLCV close covering the checkpoint.")
    else:
        extra.append("Price is the live pool snapshot; OHLCV was not available.")
    extra.append("Liquidity is the live reserve at recheck time.")
    if (
        ohlcv_low is not None
        and _positive(initial_price)
        and initial_price
        and ohlcv_low / initial_price <= RUGGED_PRICE_RATIO
        and not (price_used is not None and price_used / initial_price <= RUGGED_PRICE_RATIO)
    ):
        extra.append(
            "An OHLCV low in the window was down at least 90%; the class uses the checkpoint close, not that wick."
        )
    if lag_seconds is not None and lag_seconds > LATE_LAG_SECONDS:
        extra.append(f"Recheck ran {round(lag_seconds / 60)} minutes after the checkpoint.")
    return CheckpointResult(
        status=status,
        note=" ".join(extra),
        price_used=price_used,
        liquidity_used=spot_liquidity,
        volume_used=_usable(spot_volume) if spot_volume is None or spot_volume >= 0 else None,
        price_change_pct=change_pct(initial_price, price_used),
        liquidity_change_pct=change_pct(initial_liquidity, spot_liquidity),
        volume_change_pct=change_pct(initial_volume, _usable(spot_volume)),
        ohlcv_close=ohlcv_close,
        ohlcv_low=ohlcv_low,
        spot_price=spot_price,
    )


def survival_rules() -> dict:
    return {
        "checkpoints": ["1h", "24h"],
        "clock": (
            "Each checkpoint is scheduled from the time this process first stored the pool, "
            "not from the pool's on-chain creation time."
        ),
        "classes": [
            {
                "id": "rugged",
                "rule": (
                    "Liquidity is at or below 10% of the first sighting, or the checkpoint "
                    "price is at or below 10% of the first sighting (down 90% or more)."
                ),
            },
            {
                "id": "dead",
                "rule": (
                    "Liquidity is at or below 30% and above 10% of the first sighting, "
                    "and the price rule for rugged did not fire."
                ),
            },
            {
                "id": "alive",
                "rule": (
                    "Liquidity is still above 30% of the first sighting, and price, when it "
                    "could be read, is above 10% of the first sighting."
                ),
            },
            {
                "id": "unknown",
                "rule": (
                    "Liquidity could not be compared, and price did not meet the rugged threshold. "
                    "Unknown rechecks are left out of the survival percentages."
                ),
            },
        ],
        "price": (
            "The price used for the class is the OHLCV close of the candle that covers the "
            "checkpoint time. If that candle is missing, the live pool price is used. "
            "A wick down 90% is mentioned and does not by itself change the class."
        ),
        "liquidity": (
            "Liquidity is the pool reserve in USD at the moment of the recheck. "
            "Historical reserves are not on the OHLCV endpoint, so a late recheck "
            "is labeled with how many minutes it ran past the checkpoint."
        ),
        "volume": (
            "The rolling h1 volume is stored next to the first sighting and is not part of the class."
        ),
        "cohort": (
            "The headline rates use pools from the new-pools feed. Megafilter discoveries, "
            "when a Pro key is set, are tallied separately. Trending pools are listed and "
            "rechecked but left out of the rates, because that feed is already a selected set."
        ),
        "correlation": (
            "Pearson correlation is between the initial score and a failed outcome "
            "(dead or rugged). It is shown once at least 5 completed rechecks in that "
            "cohort have a finalized score. Unknown rechecks are excluded."
        ),
    }
