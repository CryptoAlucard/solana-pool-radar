from __future__ import annotations

import math

from radar.scoring import FLAG_ORDER, band_for

MIN_CORRELATION_PAIRS = 5
SURVIVAL_SOURCES = ("new_pools", "megafilter")
TERMINAL = ("alive", "dead", "rugged")


def _pct(part: int, whole: int) -> float | None:
    if not whole:
        return None
    return round(100 * part / whole, 1)


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 1)


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < MIN_CORRELATION_PAIRS or len(xs) != len(ys):
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    spread_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    spread_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    if spread_x == 0 or spread_y == 0:
        return None
    return round(numerator / (spread_x * spread_y), 3)


def _empty_bands() -> dict:
    return {band: {"checked": 0, "alive": 0, "dead": 0, "rugged": 0} for band in ("lower", "elevated", "high")}


def _checkpoint_stats(pools_by_id: dict[str, dict], checks: list[dict], source: str, checkpoint: str) -> dict:
    relevant = [
        check
        for check in checks
        if check["checkpoint"] == checkpoint and pools_by_id.get(check["pool_address"], {}).get("source") == source
    ]
    counts = {"pending": 0, "unknown": 0, "alive": 0, "dead": 0, "rugged": 0}
    by_band = _empty_bands()
    score_alive: list[float] = []
    score_failed: list[float] = []
    pairs_x: list[float] = []
    pairs_y: list[float] = []
    for check in relevant:
        status = check["status"]
        if status not in counts:
            continue
        counts[status] += 1
        if status not in TERMINAL:
            continue
        pool = pools_by_id.get(check["pool_address"], {})
        score = pool.get("risk_score")
        if not pool.get("score_finalized") or score is None:
            continue
        band = band_for(int(score))
        by_band[band]["checked"] += 1
        by_band[band][status] += 1
        failed = 1 if status in {"dead", "rugged"} else 0
        pairs_x.append(float(score))
        pairs_y.append(float(failed))
        if failed:
            score_failed.append(float(score))
        else:
            score_alive.append(float(score))
    checked = counts["alive"] + counts["dead"] + counts["rugged"]
    failed = counts["dead"] + counts["rugged"]
    return {
        "scheduled": len(relevant),
        "pending": counts["pending"],
        "unknown": counts["unknown"],
        "checked": checked,
        "alive": counts["alive"],
        "dead": counts["dead"],
        "rugged": counts["rugged"],
        "alive_pct": _pct(counts["alive"], checked),
        "dead_pct": _pct(counts["dead"], checked),
        "rugged_pct": _pct(counts["rugged"], checked),
        "failed_pct": _pct(failed, checked),
        "mean_score_alive": _mean(score_alive),
        "mean_score_failed": _mean(score_failed),
        "pearson_r": _pearson(pairs_x, pairs_y),
        "min_pairs_for_correlation": MIN_CORRELATION_PAIRS,
        "by_band": by_band,
    }


def _cohort_summary(pools: list[dict]) -> dict:
    scored = [pool for pool in pools if pool.get("score_finalized") and pool.get("risk_score") is not None]
    scores = [float(pool["risk_score"]) for pool in scored]
    bands = {"lower": 0, "elevated": 0, "high": 0}
    flags = {flag: 0 for flag in FLAG_ORDER}
    for pool in scored:
        bands[band_for(int(pool["risk_score"]))] += 1
        for flag in pool.get("flags") or []:
            if flag in flags:
                flags[flag] += 1
    return {
        "seen": len(pools),
        "scored": len(scored),
        "unscored": len(pools) - len(scored),
        "median_score": _median(scores),
        "mean_score": _mean(scores),
        "bands": bands,
        "flags": flags,
    }


def summarize(pools: list[dict], checks: list[dict]) -> dict:
    by_source: dict[str, list[dict]] = {}
    pools_by_id = {}
    for pool in pools:
        by_source.setdefault(pool.get("source") or "", []).append(pool)
        pools_by_id[pool["pool_address"]] = pool
    new_pools = by_source.get("new_pools", [])
    mega = by_source.get("megafilter", [])
    trending = by_source.get("trending", [])
    return {
        "new_pools": _cohort_summary(new_pools),
        "megafilter": _cohort_summary(mega),
        "trending_seen": len(trending),
        "megafilter_seen": len(mega),
        "survival": {
            checkpoint: _checkpoint_stats(pools_by_id, checks, "new_pools", checkpoint)
            for checkpoint in ("1h", "24h")
        },
        "megafilter_survival": {
            checkpoint: _checkpoint_stats(pools_by_id, checks, "megafilter", checkpoint)
            for checkpoint in ("1h", "24h")
        },
    }
