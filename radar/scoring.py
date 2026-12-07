"""Risk score for a newly seen Solana pool.

Higher is riskier. The score is 0–100 and is the sum of eight components.
Missing inputs add a smaller fixed amount, except honeypot, which adds
nothing when the status is unknown. See `component_rules()` for the rubric.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from radar.values import fmt_pct, fmt_usd, normalize_authority, normalize_honeypot

W_LIQUIDITY = 18
W_ACTIVITY = 14
W_GT = 14
W_MINT = 14
W_FREEZE = 10
W_HONEYPOT = 16
W_HOLDERS = 6
W_CONCENTRATION = 8

WEIGHTS = {
    "liquidity": W_LIQUIDITY,
    "activity": W_ACTIVITY,
    "gt_score": W_GT,
    "mint_authority": W_MINT,
    "freeze_authority": W_FREEZE,
    "honeypot": W_HONEYPOT,
    "holders": W_HOLDERS,
    "concentration": W_CONCENTRATION,
}

LIQ_DUST = 1_000
LIQ_LOW = 5_000
LIQ_THIN = 15_000
LIQ_MODEST = 50_000
P_LIQ_DUST = 18
P_LIQ_LOW = 15
P_LIQ_THIN = 8
P_LIQ_MODEST = 3
P_LIQ_UNKNOWN = 9

TRADERS_5 = 5
TRADERS_10 = 10
TRADERS_25 = 25
TRADERS_80 = 80
P_TRADERS_UNDER_5 = 14
P_TRADERS_UNDER_10 = 11
P_TRADERS_UNDER_25 = 6
P_TRADERS_UNDER_80 = 2
P_TRADERS_UNKNOWN = 6

GT_20 = 20
GT_40 = 40
GT_60 = 60
GT_75 = 75
P_GT_UNDER_20 = 14
P_GT_UNDER_40 = 11
P_GT_UNDER_60 = 5
P_GT_UNDER_75 = 2
P_GT_UNKNOWN = 6

P_MINT_UNKNOWN = 6
P_FREEZE_UNKNOWN = 4

HOLDERS_20 = 20
HOLDERS_50 = 50
HOLDERS_150 = 150
P_HOLDERS_UNDER_20 = 6
P_HOLDERS_UNDER_50 = 4
P_HOLDERS_UNDER_150 = 2
P_HOLDERS_UNKNOWN = 2

DEV_MID = 10
DEV_FLAG = 20
P_DEV_MID = 4
P_DEV_FLAG = 8
TOP_MILD = 35
TOP_FLAG = 50
TOP_HEAVY = 70
P_TOP_MILD = 2
P_TOP_FLAG = 5
P_TOP_HEAVY = 8
P_CONCENTRATION_UNKNOWN = 3

FLAG_LOW_LIQ = "LOW-LIQ"
FLAG_FEW_TRADERS = "FEW-TRADERS"
FLAG_MINT = "MINT-AUTH"
FLAG_FREEZE = "FREEZE-AUTH"
FLAG_HONEYPOT = "HONEYPOT"
FLAG_GT = "GT<40"
FLAG_DEV = "DEV>=20%"
FLAG_HOLDERS = "FEW-HOLDERS"
FLAG_TOP = "TOP10"

FLAG_ORDER = (
    FLAG_LOW_LIQ,
    FLAG_FEW_TRADERS,
    FLAG_MINT,
    FLAG_FREEZE,
    FLAG_HONEYPOT,
    FLAG_GT,
    FLAG_DEV,
    FLAG_HOLDERS,
    FLAG_TOP,
)


@dataclass
class ScoreInput:
    liquidity_usd: float | None = None
    unique_traders: int | None = None
    buys: int | None = None
    sells: int | None = None
    buyers: int | None = None
    sellers: int | None = None
    activity_window: str = "h1"
    gt_score: float | None = None
    mint_authority: str | None = None
    freeze_authority: str | None = None
    is_honeypot: object = None
    holders_count: int | None = None
    top10_holder_pct: float | None = None
    dev_holder_pct: float | None = None
    top_holder_pct: float | None = None


@dataclass
class Reason:
    code: str
    label: str
    points: int
    max_points: int
    status: str
    detail: str
    flags: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class ScoreResult:
    score: int
    band: str
    reasons: list[Reason]

    @property
    def flags(self) -> list[str]:
        found: list[str] = []
        for reason in self.reasons:
            for flag in reason.flags:
                if flag not in found:
                    found.append(flag)
        return sorted(found, key=lambda item: FLAG_ORDER.index(item) if item in FLAG_ORDER else 99)

    def as_dict(self) -> dict:
        return {
            "score": self.score,
            "band": self.band,
            "flags": self.flags,
            "reasons": [reason.as_dict() for reason in self.reasons],
        }


def band_for(score: int) -> str:
    if score >= 70:
        return "high"
    if score >= 40:
        return "elevated"
    return "lower"


def _reason(code, label, points, status, detail, flags=None) -> Reason:
    return Reason(
        code=code,
        label=label,
        points=int(points),
        max_points=WEIGHTS[code],
        status=status,
        detail=detail,
        flags=list(flags or []),
    )


def _liquidity(value: float | None) -> Reason:
    if value is None or value < 0:
        return _reason(
            "liquidity",
            "Liquidity",
            P_LIQ_UNKNOWN,
            "unknown",
            "Reserve was missing, so this adds a partial penalty.",
        )
    if value < LIQ_DUST:
        points, flag = P_LIQ_DUST, FLAG_LOW_LIQ
    elif value < LIQ_LOW:
        points, flag = P_LIQ_LOW, FLAG_LOW_LIQ
    elif value < LIQ_THIN:
        points, flag = P_LIQ_THIN, None
    elif value < LIQ_MODEST:
        points, flag = P_LIQ_MODEST, None
    else:
        points, flag = 0, None
    detail = f"Reserve {fmt_usd(value)}."
    if flag:
        detail += f" LOW-LIQ is under {fmt_usd(LIQ_LOW)}."
    return _reason(
        "liquidity",
        "Liquidity",
        points,
        "risk" if points else "clear",
        detail,
        [flag] if flag else [],
    )


def _trader_count(data: ScoreInput) -> tuple[int | None, str]:
    window = data.activity_window or "h1"
    if data.unique_traders is not None:
        return data.unique_traders, f"unique traders in the {window} window"
    if data.buyers is not None and data.sellers is not None:
        return data.buyers + data.sellers, f"buyers+sellers in the {window} window"
    if data.buys is not None and data.sells is not None:
        return data.buys + data.sells, f"buys+sells in the {window} window"
    return None, f"trader counts in the {window} window"


def _activity(data: ScoreInput) -> Reason:
    count, basis = _trader_count(data)
    if count is None:
        return _reason(
            "activity",
            "Traders",
            P_TRADERS_UNKNOWN,
            "unknown",
            f"No {basis} were available, so this adds a partial penalty.",
        )
    if count < TRADERS_5:
        points, flag = P_TRADERS_UNDER_5, FLAG_FEW_TRADERS
    elif count < TRADERS_10:
        points, flag = P_TRADERS_UNDER_10, FLAG_FEW_TRADERS
    elif count < TRADERS_25:
        points, flag = P_TRADERS_UNDER_25, None
    elif count < TRADERS_80:
        points, flag = P_TRADERS_UNDER_80, None
    else:
        points, flag = 0, None
    detail = f"{count} {basis}."
    if flag:
        detail += f" FEW-TRADERS is under {TRADERS_10}."
    return _reason(
        "activity",
        "Traders",
        points,
        "risk" if points else "clear",
        detail,
        [flag] if flag else [],
    )


def _gt(value: float | None) -> Reason:
    if value is None:
        return _reason(
            "gt_score",
            "GT score",
            P_GT_UNKNOWN,
            "unknown",
            "GT score was missing, so this adds a partial penalty.",
        )
    if value < GT_20:
        points, flag = P_GT_UNDER_20, FLAG_GT
    elif value < GT_40:
        points, flag = P_GT_UNDER_40, FLAG_GT
    elif value < GT_60:
        points, flag = P_GT_UNDER_60, None
    elif value < GT_75:
        points, flag = P_GT_UNDER_75, None
    else:
        points, flag = 0, None
    detail = f"GT score {value:.1f}."
    if flag:
        detail += f" GT<40 means the score is under {GT_40}."
    return _reason(
        "gt_score",
        "GT score",
        points,
        "risk" if points else "clear",
        detail,
        [flag] if flag else [],
    )


def _authority(code: str, label: str, value, yes_flag: str, unknown_points: int) -> Reason:
    state = normalize_authority(value)
    if state == "unknown":
        return _reason(
            code,
            label,
            unknown_points,
            "unknown",
            f"{label} was not indexed, so this adds a partial penalty.",
        )
    if state == "yes":
        return _reason(
            code,
            label,
            WEIGHTS[code],
            "risk",
            f"{label} is enabled.",
            [yes_flag],
        )
    return _reason(code, label, 0, "clear", f"{label} is not enabled.")


def _honeypot(value) -> Reason:
    state = normalize_honeypot(value)
    if state == "yes":
        return _reason(
            "honeypot",
            "Honeypot",
            W_HONEYPOT,
            "risk",
            "The token is flagged as a honeypot.",
            [FLAG_HONEYPOT],
        )
    if state == "no":
        return _reason("honeypot", "Honeypot", 0, "clear", "The token is not flagged as a honeypot.")
    return _reason(
        "honeypot",
        "Honeypot",
        0,
        "unknown",
        "Honeypot status is unknown, so it adds no points. This is common on Solana.",
    )


def _holders(count: int | None) -> Reason:
    if count is None:
        return _reason(
            "holders",
            "Holders",
            P_HOLDERS_UNKNOWN,
            "unknown",
            "Holder count was missing, so this adds a partial penalty.",
        )
    if count < HOLDERS_20:
        points, flag = P_HOLDERS_UNDER_20, FLAG_HOLDERS
    elif count < HOLDERS_50:
        points, flag = P_HOLDERS_UNDER_50, None
    elif count < HOLDERS_150:
        points, flag = P_HOLDERS_UNDER_150, None
    else:
        points, flag = 0, None
    detail = f"{count} holders."
    if flag:
        detail += f" FEW-HOLDERS is under {HOLDERS_20}."
    return _reason(
        "holders",
        "Holders",
        points,
        "risk" if points else "clear",
        detail,
        [flag] if flag else [],
    )


def _dev_points(dev: float | None) -> tuple[int | None, str | None]:
    if dev is None:
        return None, None
    if dev >= DEV_FLAG:
        return P_DEV_FLAG, FLAG_DEV
    if dev >= DEV_MID:
        return P_DEV_MID, None
    return 0, None


def _top_points(top: float | None) -> tuple[int | None, str | None]:
    if top is None:
        return None, None
    if top >= TOP_HEAVY:
        return P_TOP_HEAVY, FLAG_TOP
    if top >= TOP_FLAG:
        return P_TOP_FLAG, FLAG_TOP
    if top >= TOP_MILD:
        return P_TOP_MILD, None
    return 0, None


def _concentration(data: ScoreInput) -> Reason:
    dev = data.dev_holder_pct
    tops = [value for value in (data.top10_holder_pct, data.top_holder_pct) if value is not None]
    top = max(tops) if tops else None
    dev_points, dev_flag = _dev_points(dev)
    top_points, top_flag = _top_points(top)
    known = [points for points in (dev_points, top_points) if points is not None]
    bits = []
    if dev is not None:
        bits.append(f"developer holds {fmt_pct(dev)}")
    else:
        bits.append("developer holding was missing")
    if data.top10_holder_pct is not None:
        bits.append(f"top 10 hold {fmt_pct(data.top10_holder_pct)}")
    if data.top_holder_pct is not None:
        bits.append(f"largest holder has {fmt_pct(data.top_holder_pct)}")
    if data.top10_holder_pct is None and data.top_holder_pct is None:
        bits.append("top-holder distribution was missing")
    if not known:
        return _reason(
            "concentration",
            "Concentration",
            P_CONCENTRATION_UNKNOWN,
            "unknown",
            "Developer and top-holder figures were both missing, so this adds a partial penalty.",
        )
    flags = [flag for flag in (dev_flag, top_flag) if flag]
    points = max(known)
    return _reason(
        "concentration",
        "Concentration",
        points,
        "risk" if points else "clear",
        "; ".join(bits) + ".",
        flags,
    )


def score_pool(data: ScoreInput) -> ScoreResult:
    reasons = [
        _liquidity(data.liquidity_usd),
        _activity(data),
        _gt(data.gt_score),
        _authority("mint_authority", "Mint authority", data.mint_authority, FLAG_MINT, P_MINT_UNKNOWN),
        _authority(
            "freeze_authority",
            "Freeze authority",
            data.freeze_authority,
            FLAG_FREEZE,
            P_FREEZE_UNKNOWN,
        ),
        _honeypot(data.is_honeypot),
        _holders(data.holders_count),
        _concentration(data),
    ]
    total = min(100, sum(reason.points for reason in reasons))
    return ScoreResult(score=total, band=band_for(total), reasons=reasons)


def component_rules() -> list[dict]:
    """Rubric text built from the same constants the scorer uses."""
    return [
        {
            "code": "liquidity",
            "label": "Liquidity",
            "max": W_LIQUIDITY,
            "rule": (
                f"Pool reserve in USD. {P_LIQ_DUST} points under ${LIQ_DUST:,}, "
                f"{P_LIQ_LOW} points from ${LIQ_DUST:,} up to but not including ${LIQ_LOW:,}, "
                f"{P_LIQ_THIN} points from ${LIQ_LOW:,} up to but not including ${LIQ_THIN:,}, "
                f"{P_LIQ_MODEST} points from ${LIQ_THIN:,} up to but not including ${LIQ_MODEST:,}, "
                f"and 0 at ${LIQ_MODEST:,} or more. "
                f"LOW-LIQ is only under ${LIQ_LOW:,}. A missing reserve adds {P_LIQ_UNKNOWN}."
            ),
        },
        {
            "code": "activity",
            "label": "Traders",
            "max": W_ACTIVITY,
            "rule": (
                "Unique traders in the h1 window when GeckoTerminal sends that field; "
                "otherwise buyers plus sellers; otherwise buys plus sells. "
                f"{P_TRADERS_UNDER_5} points under {TRADERS_5}, "
                f"{P_TRADERS_UNDER_10} from {TRADERS_5} up to but not including {TRADERS_10}, "
                f"{P_TRADERS_UNDER_25} from {TRADERS_10} up to but not including {TRADERS_25}, "
                f"{P_TRADERS_UNDER_80} from {TRADERS_25} up to but not including {TRADERS_80}, "
                f"and 0 at {TRADERS_80} or more. "
                f"FEW-TRADERS is under {TRADERS_10}. Missing counts add {P_TRADERS_UNKNOWN}."
            ),
        },
        {
            "code": "gt_score",
            "label": "GT score",
            "max": W_GT,
            "rule": (
                f"GeckoTerminal GT score, where higher is better. "
                f"{P_GT_UNDER_20} points under {GT_20}, "
                f"{P_GT_UNDER_40} from {GT_20} up to but not including {GT_40}, "
                f"{P_GT_UNDER_60} from {GT_40} up to but not including {GT_60}, "
                f"{P_GT_UNDER_75} from {GT_60} up to but not including {GT_75}, "
                f"and 0 at {GT_75} or more. "
                f"GT<40 is under {GT_40}. A missing score adds {P_GT_UNKNOWN}."
            ),
        },
        {
            "code": "mint_authority",
            "label": "Mint authority",
            "max": W_MINT,
            "rule": (
                f"{W_MINT} points when mint authority is still enabled (MINT-AUTH), "
                f"0 when it is not. If GeckoTerminal has no value and the Solana mint "
                f"account was not read, this adds {P_MINT_UNKNOWN}. "
                "When the two sources disagree, the score treats the authority as enabled."
            ),
        },
        {
            "code": "freeze_authority",
            "label": "Freeze authority",
            "max": W_FREEZE,
            "rule": (
                f"{W_FREEZE} points when freeze authority is still enabled (FREEZE-AUTH), "
                f"0 when it is not. Unknown adds {P_FREEZE_UNKNOWN}. "
                "A disagreement between GeckoTerminal and the mint account is scored as enabled."
            ),
        },
        {
            "code": "honeypot",
            "label": "Honeypot",
            "max": W_HONEYPOT,
            "rule": (
                f"{W_HONEYPOT} points when is_honeypot is true (HONEYPOT), "
                "0 when it is false, and 0 when it is unknown. "
                "Unknown does not raise the score: on Solana the field is often unknown, "
                "and megafilter's no_honeypot check does not support Solana."
            ),
        },
        {
            "code": "holders",
            "label": "Holders",
            "max": W_HOLDERS,
            "rule": (
                f"{P_HOLDERS_UNDER_20} points under {HOLDERS_20} holders (FEW-HOLDERS), "
                f"{P_HOLDERS_UNDER_50} from {HOLDERS_20} up to but not including {HOLDERS_50}, "
                f"{P_HOLDERS_UNDER_150} from {HOLDERS_50} up to but not including {HOLDERS_150}, "
                f"and 0 at {HOLDERS_150} or more. A missing count adds {P_HOLDERS_UNKNOWN}. "
                "Brand-new tokens often have a null holder count on the first read; "
                "that unknown penalty is kept, and the score is not rewritten later."
            ),
        },
        {
            "code": "concentration",
            "label": "Concentration",
            "max": W_CONCENTRATION,
            "rule": (
                "Developer holding, plus the higher of the top-10 share and the largest "
                "single holder (the Pro top_holders endpoint, when a key is set). "
                f"Developer: {P_DEV_FLAG} points at {DEV_FLAG:g}% or more (DEV>=20%), "
                f"{P_DEV_MID} from {DEV_MID:g}% up to but not including {DEV_FLAG:g}%, else 0. "
                f"Top holder or top 10: {P_TOP_HEAVY} points at {TOP_HEAVY:g}% or more, "
                f"{P_TOP_FLAG} from {TOP_FLAG:g}% up to but not including {TOP_HEAVY:g}% "
                f"(TOP10 at {TOP_FLAG:g}% or more), "
                f"{P_TOP_MILD} from {TOP_MILD:g}% up to but not including {TOP_FLAG:g}%, else 0. "
                f"When both sides exist, the component keeps the higher point value and "
                f"still lists every flag that fired, capped at {W_CONCENTRATION}. "
                f"When both sides are missing, it adds {P_CONCENTRATION_UNKNOWN}."
            ),
        },
    ]
