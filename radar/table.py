from __future__ import annotations

from radar.values import fmt_usd


def format_table(pools: list[dict]) -> str:
    header = f"{'pool':<28} {'liq':>10} {'traders':>8} {'gt':>6} {'score':>6}  flags"
    lines = [header, "-" * len(header)]
    for pool in pools:
        gt = pool.get("gt_score")
        score = pool.get("risk_score")
        traders = pool.get("initial_unique_traders")
        flags = " ".join(pool.get("flags") or [])
        if not pool.get("score_finalized"):
            score_text = "…"
            flags = flags or "scoring"
        else:
            score_text = "—" if score is None else str(score)
        lines.append(
            f"{(pool.get('name') or '')[:28]:<28} "
            f"{fmt_usd(pool.get('initial_liquidity_usd')):>10} "
            f"{('—' if traders is None else str(traders)):>8} "
            f"{('—' if gt is None else f'{gt:.1f}'):>6} "
            f"{score_text:>6}  {flags}"
        )
    if len(lines) == 2:
        lines.append("(no pools stored yet)")
    return "\n".join(lines)
