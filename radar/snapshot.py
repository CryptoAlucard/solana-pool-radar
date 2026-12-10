from __future__ import annotations

from radar import __version__
from radar.scoring import component_rules
from radar.solana_mint import rpc_host
from radar.stats import summarize
from radar.survival import survival_rules
from radar.timeutil import iso, utcnow

DISCLAIMER = (
    "Flags and the 0–100 score are heuristics computed from public market data. "
    "They are not a credit rating, not a security audit, and not financial advice. "
    "This tool does not recommend buying or selling anything."
)


def methodology() -> dict:
    return {
        "disclaimer": DISCLAIMER,
        "score": {
            "direction": "Higher is riskier. 0 is the calm end of this heuristic and 100 is every component at its cap.",
            "bands": [
                {"id": "lower", "label": "Lower", "from": 0, "to": 39},
                {"id": "elevated", "label": "Elevated", "from": 40, "to": 69},
                {"id": "high", "label": "High", "from": 70, "to": 100},
            ],
            "components": component_rules(),
            "unknown_note": (
                "Only pool type and thin curve reserve add points. The older market and token checks "
                "are listed on each pool for context, with their flags, and add nothing to the score."
            ),
            "not_in_score": (
                "The pool's own reported price change is shown for context and is not part of the score. "
                "Price enters the survival class at the 1h and 24h rechecks."
            ),
        },
        "survival": survival_rules(),
    }


def _api_view(settings, client) -> dict:
    mode = settings.mode
    if mode != "pro":
        pro = "off"
    elif client.pro_blocked:
        pro = "blocked"
    else:
        pro = "on"
    hosts = {
        "keyless": "api.geckoterminal.com",
        "demo": "api.coingecko.com",
        "pro": "pro-api.coingecko.com",
    }
    return {
        "mode": mode,
        "label": {"keyless": "Keyless GeckoTerminal", "demo": "CoinGecko Demo", "pro": "CoinGecko Pro"}[mode],
        "host": hosts[mode],
        "pro_endpoints": pro,
        "solana_rpc": bool(settings.solana_rpc_url),
        "solana_rpc_host": rpc_host(settings.solana_rpc_url),
    }


def build_snapshot(db, settings, client) -> dict:
    pools = db.list_pools(300)
    return {
        "generated_at": iso(utcnow()),
        "version": __version__,
        "api": _api_view(settings, client),
        "collector": db.state(),
        "stats": summarize(db.pool_summaries(), db.check_rows()),
        "methodology": methodology(),
        "pools": pools,
    }
