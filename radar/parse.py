from __future__ import annotations

import re
from dataclasses import dataclass, field

from radar.values import to_float, to_int

KNOWN_QUOTES = {
    "So11111111111111111111111111111111111111112": "SOL",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
}

_DEV_LABEL = re.compile(r"\b(dev|developer|deployer|creator|team)\b", re.IGNORECASE)


@dataclass
class ParsedPool:
    pool_address: str
    network: str
    name: str
    dex: str | None
    base_token_address: str
    base_token_symbol: str | None
    base_token_name: str | None
    quote_token_address: str | None
    quote_token_symbol: str | None
    pool_created_at: str | None
    liquidity_usd: float | None
    price_usd: float | None
    volume_h1_usd: float | None
    price_change_h1: float | None
    fdv_usd: float | None
    unique_traders: int | None
    buys: int | None
    sells: int | None
    buyers: int | None
    sellers: int | None
    activity_window: str


@dataclass
class TokenFacts:
    gt_score: float | None = None
    gt_score_details: dict = field(default_factory=dict)
    mint_authority: str | None = None
    freeze_authority: str | None = None
    is_honeypot: object = None
    holders_count: int | None = None
    top10_holder_pct: float | None = None
    dev_holder_pct: float | None = None
    dev_address: str | None = None
    is_nsfw: bool = False
    image_url: str | None = None
    name: str | None = None
    symbol: str | None = None
    launchpad: dict | None = None
    top_holder_pct: float | None = None
    labeled_dev_pct: float | None = None
    holders_source: str | None = None

    def as_dict(self) -> dict:
        return {
            "gt_score": self.gt_score,
            "gt_score_details": self.gt_score_details,
            "mint_authority": self.mint_authority,
            "freeze_authority": self.freeze_authority,
            "is_honeypot": self.is_honeypot,
            "holders_count": self.holders_count,
            "top10_holder_pct": self.top10_holder_pct,
            "dev_holder_pct": self.dev_holder_pct,
            "dev_address": self.dev_address,
            "is_nsfw": self.is_nsfw,
            "image_url": self.image_url,
            "name": self.name,
            "symbol": self.symbol,
            "launchpad": self.launchpad,
            "top_holder_pct": self.top_holder_pct,
            "labeled_dev_pct": self.labeled_dev_pct,
            "holders_source": self.holders_source,
        }

    @classmethod
    def from_dict(cls, raw: dict | None) -> TokenFacts | None:
        if not raw:
            return None
        return cls(
            gt_score=raw.get("gt_score"),
            gt_score_details=raw.get("gt_score_details") or {},
            mint_authority=raw.get("mint_authority"),
            freeze_authority=raw.get("freeze_authority"),
            is_honeypot=raw.get("is_honeypot"),
            holders_count=raw.get("holders_count"),
            top10_holder_pct=raw.get("top10_holder_pct"),
            dev_holder_pct=raw.get("dev_holder_pct"),
            dev_address=raw.get("dev_address"),
            is_nsfw=bool(raw.get("is_nsfw")),
            image_url=raw.get("image_url"),
            name=raw.get("name"),
            symbol=raw.get("symbol"),
            launchpad=raw.get("launchpad"),
            top_holder_pct=raw.get("top_holder_pct"),
            labeled_dev_pct=raw.get("labeled_dev_pct"),
            holders_source=raw.get("holders_source"),
        )


def _rel_id(item: dict, name: str) -> str | None:
    rel = ((item.get("relationships") or {}).get(name) or {}).get("data") or {}
    gid = rel.get("id")
    return str(gid) if gid else None


def _split_gid(gid: str | None) -> tuple[str | None, str | None]:
    if not gid or "_" not in gid:
        return None, None
    network, address = gid.split("_", 1)
    return network, address


def _index_included(payload: dict) -> dict[str, dict]:
    indexed: dict[str, dict] = {}
    for item in payload.get("included") or []:
        gid = item.get("id")
        if gid:
            indexed[str(gid)] = item.get("attributes") or {}
    return indexed


def _symbols_from_name(name: str | None) -> tuple[str | None, str | None]:
    parts = [part.strip() for part in (name or "").split("/") if part.strip()]
    if len(parts) >= 2:
        return parts[0], parts[1]
    if parts:
        return parts[0], None
    return None, None


def _activity(transactions: dict | None) -> tuple[int | None, int | None, int | None, int | None, int | None, str]:
    tx = transactions or {}
    if tx.get("h1"):
        window_name, window = "h1", tx.get("h1") or {}
    elif tx.get("m5"):
        window_name, window = "m5", tx.get("m5") or {}
    else:
        return None, None, None, None, None, "h1"
    return (
        to_int(window.get("unique_traders")),
        to_int(window.get("buys")),
        to_int(window.get("sells")),
        to_int(window.get("buyers")),
        to_int(window.get("sellers")),
        window_name,
    )


def parse_pool(item: dict, included: dict[str, dict] | None = None) -> ParsedPool | None:
    if item.get("type") not in (None, "pool"):
        return None
    attrs = item.get("attributes") or {}
    address = attrs.get("address")
    if not address:
        return None
    included = included or {}
    base_gid = _rel_id(item, "base_token")
    quote_gid = _rel_id(item, "quote_token")
    dex_gid = _rel_id(item, "dex")
    base_net, base_addr = _split_gid(base_gid)
    quote_net, quote_addr = _split_gid(quote_gid)
    network = base_net or quote_net or "solana"
    base_attrs = included.get(base_gid or "", {})
    quote_attrs = included.get(quote_gid or "", {})
    dex_attrs = included.get(dex_gid or "", {})
    name = attrs.get("name") or ""
    name_base, name_quote = _symbols_from_name(name)
    base_symbol = base_attrs.get("symbol") or name_base
    quote_symbol = quote_attrs.get("symbol") or name_quote
    price = to_float(attrs.get("base_token_price_usd"))
    subject_addr = base_addr
    subject_symbol = base_symbol
    subject_name = base_attrs.get("name")
    if base_addr in KNOWN_QUOTES and quote_addr and quote_addr not in KNOWN_QUOTES:
        subject_addr = quote_addr
        subject_symbol = quote_symbol
        subject_name = quote_attrs.get("name")
        price = to_float(attrs.get("quote_token_price_usd"))
    if not subject_addr:
        return None
    unique, buys, sells, buyers, sellers, window = _activity(attrs.get("transactions"))
    volume = (attrs.get("volume_usd") or {}).get("h1")
    if volume is None:
        volume = (attrs.get("volume_usd") or {}).get("m5")
    change = (attrs.get("price_change_percentage") or {}).get("h1")
    dex = dex_attrs.get("name") or (dex_gid.split("_", 1)[-1] if dex_gid else None)
    return ParsedPool(
        pool_address=str(address),
        network=network,
        name=name,
        dex=dex,
        base_token_address=subject_addr,
        base_token_symbol=subject_symbol,
        base_token_name=subject_name,
        quote_token_address=quote_addr,
        quote_token_symbol=quote_symbol if subject_addr == base_addr else base_symbol,
        pool_created_at=attrs.get("pool_created_at"),
        liquidity_usd=to_float(attrs.get("reserve_in_usd")),
        price_usd=price,
        volume_h1_usd=to_float(volume),
        price_change_h1=to_float(change),
        fdv_usd=to_float(attrs.get("fdv_usd")),
        unique_traders=unique,
        buys=buys,
        sells=sells,
        buyers=buyers,
        sellers=sellers,
        activity_window=window,
    )


@dataclass
class MarketSnapshot:
    pool_address: str
    base_token_address: str | None
    liquidity_usd: float | None
    base_price_usd: float | None
    quote_price_usd: float | None
    volume_h1_usd: float | None


def parse_snapshots(payload: dict | None) -> list[MarketSnapshot]:
    if not isinstance(payload, dict):
        return []
    snapshots: list[MarketSnapshot] = []
    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        attrs = item.get("attributes") or {}
        address = attrs.get("address")
        if not address:
            continue
        _network, base_addr = _split_gid(_rel_id(item, "base_token"))
        volume = (attrs.get("volume_usd") or {}).get("h1")
        snapshots.append(
            MarketSnapshot(
                pool_address=str(address),
                base_token_address=base_addr,
                liquidity_usd=to_float(attrs.get("reserve_in_usd")),
                base_price_usd=to_float(attrs.get("base_token_price_usd")),
                quote_price_usd=to_float(attrs.get("quote_token_price_usd")),
                volume_h1_usd=to_float(volume),
            )
        )
    return snapshots


def parse_pool_list(payload: dict | None) -> list[ParsedPool]:
    if not isinstance(payload, dict):
        return []
    included = _index_included(payload)
    pools: list[ParsedPool] = []
    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        try:
            parsed = parse_pool(item, included)
        except (TypeError, ValueError, KeyError):
            continue
        if parsed and parsed.network == "solana":
            pools.append(parsed)
    return pools


def _https(url) -> str | None:
    if isinstance(url, str) and url.startswith("https://"):
        return url
    return None


def parse_token_info(payload: dict | None) -> TokenFacts | None:
    data = (payload or {}).get("data") if isinstance(payload, dict) else None
    attrs = (data or {}).get("attributes") if isinstance(data, dict) else None
    if not isinstance(attrs, dict):
        return None
    holders = attrs.get("holders") or {}
    if not isinstance(holders, dict):
        holders = {}
    distribution = holders.get("distribution_percentage") or {}
    if not isinstance(distribution, dict):
        distribution = {}
    launchpad = attrs.get("launchpad_details")
    if not isinstance(launchpad, dict):
        launchpad = None
    count = holders.get("count")
    return TokenFacts(
        gt_score=to_float(attrs.get("gt_score")),
        gt_score_details=attrs.get("gt_score_details") or {},
        mint_authority=attrs.get("mint_authority"),
        freeze_authority=attrs.get("freeze_authority"),
        is_honeypot=attrs.get("is_honeypot"),
        holders_count=to_int(count) if count is not None else None,
        top10_holder_pct=to_float(distribution.get("top_10")),
        dev_holder_pct=to_float(attrs.get("developer_holding_percentage")),
        dev_address=attrs.get("developer_address"),
        is_nsfw=bool(attrs.get("is_nsfw")),
        image_url=_https(attrs.get("image_url")),
        name=attrs.get("name"),
        symbol=attrs.get("symbol"),
        launchpad=launchpad,
        holders_source="token_info" if count is not None else None,
    )


def parse_top_holders(payload: dict | None) -> tuple[float | None, float | None]:
    data = (payload or {}).get("data") if isinstance(payload, dict) else None
    attrs = (data or {}).get("attributes") if isinstance(data, dict) else None
    holders = (attrs or {}).get("holders") if isinstance(attrs, dict) else None
    if not isinstance(holders, list):
        return None, None
    percentages: list[float] = []
    labeled: list[float] = []
    for holder in holders:
        if not isinstance(holder, dict):
            continue
        pct = to_float(holder.get("percentage"))
        if pct is None:
            continue
        percentages.append(pct)
        label = f"{holder.get('label') or ''} {holder.get('wallet_tag') or ''}"
        if _DEV_LABEL.search(label):
            labeled.append(pct)
    top = max(percentages) if percentages else None
    dev = max(labeled) if labeled else None
    return top, dev


def parse_holders_chart(payload: dict | None) -> int | None:
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    series = None
    if isinstance(data, dict):
        attrs = data.get("attributes") or {}
        if isinstance(attrs, dict):
            series = (
                attrs.get("token_holders_list")
                or attrs.get("holders_chart")
                or attrs.get("holders_list")
                or attrs.get("holders")
            )
    if series is None and isinstance(data, list):
        series = data
    if not isinstance(series, list) or not series:
        return None
    points: list[tuple[float, object]] = []
    for item in series:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            points.append((to_float(item[0]) or 0, item[1]))
        elif isinstance(item, dict):
            stamp = item.get("timestamp", item.get("t", item.get("date", 0)))
            value = item.get("count", item.get("holders", item.get("value")))
            points.append((to_float(stamp) or 0, value))
    if not points:
        return None
    points.sort(key=lambda item: item[0])
    return to_int(points[-1][1])


def parse_ohlcv(payload: dict | None) -> list[list[float]]:
    attrs = ((payload or {}).get("data") or {}).get("attributes") if isinstance(payload, dict) else None
    rows = (attrs or {}).get("ohlcv_list") if isinstance(attrs, dict) else None
    candles: list[list[float]] = []
    for row in rows or []:
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            continue
        try:
            volume = float(row[5]) if len(row) > 5 else 0.0
            candles.append([float(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[4]), volume])
        except (TypeError, ValueError):
            continue
    return candles
