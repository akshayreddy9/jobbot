"""AI usage report (for Settings and the Telegram /usage command)."""
from datetime import date, timedelta

from . import db


def report() -> dict:
    """Totals for today, the last 7 days and this month, per provider."""
    today = date.today()
    ranges = {
        "today": today.isoformat(),
        "last_7_days": (today - timedelta(days=6)).isoformat(),
        "this_month": today.replace(day=1).isoformat(),
    }
    out = {}
    with db.connect() as conn:
        for name, since in ranges.items():
            rows = conn.execute(
                """SELECT provider, COUNT(*) AS calls, SUM(1 - ok) AS failed, SUM(seconds) AS seconds,
                          SUM(chars_in) AS chars_in, SUM(chars_out) AS chars_out,
                          SUM(tokens_in) AS tokens_in, SUM(tokens_out) AS tokens_out, SUM(cost_usd) AS cost_usd
                   FROM ai_usage WHERE day >= ? GROUP BY provider ORDER BY calls DESC""", (since,)).fetchall()
            out[name] = [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in dict(r).items()} for r in rows]
    return out


def as_text(rep: dict | None = None) -> str:
    """A short plain-text version for Telegram."""
    rep = rep or report()
    lines = []
    for title, key in (("Today", "today"), ("Last 7 days", "last_7_days"), ("This month", "this_month")):
        rows = rep[key]
        if not rows:
            lines.append(f"{title}: no AI calls")
            continue
        parts = []
        for r in rows:
            s = f"{r['provider']}: {r['calls']} calls"
            if r.get("failed"):
                s += f" ({r['failed']} failed)"
            if r.get("tokens_in") or r.get("tokens_out"):
                s += f", {_k(r.get('tokens_in'))} in / {_k(r.get('tokens_out'))} out tokens"
            if r.get("cost_usd"):
                s += f", ${r['cost_usd']:.2f}"
            parts.append(s)
        lines.append(f"{title}: " + "; ".join(parts))
    lines.append("Plan limits for Claude Pro/Max are only shown by Claude itself (/usage in Claude Code).")
    return "\n".join(lines)


def _k(n) -> str:
    n = n or 0
    return f"{n / 1_000_000:.1f}M" if n >= 1_000_000 else f"{n / 1000:.1f}k" if n >= 1000 else str(n)
