"""The daily digest: one short message with everything worth knowing today."""
from datetime import date, timedelta

from . import apply_queue, db, happenings, outreach, power, tracker
from .config import load_config


def digest_text() -> str:
    cfg = load_config()
    t = tracker.today(int(cfg.get("daily_target", 5)))
    q = apply_queue.status(cfg)
    lines = [f"☀️ JobBot · {date.today():%a %d %b}",
             f"Applied today: {t['applied_today']}/{t['daily_target']}",
             f"Queue: {q['queued']} waiting" + (" (paused)" if q["paused"] else f", applies {q['hours']}")]
    fits = [j for j in t["do_next"] if j["fit_label"] == "fit"][:5]
    if fits:
        lines.append("\nBest new matches:")
        lines += [f"• #{j['id']} {j['title']} · {j['company']} ({j['fit_score']})" for j in fits]
        lines.append("Send /jobs to build resumes or queue them.")
    if t["follow_ups"]:
        lines.append(f"\nFollow-ups due: {len(t['follow_ups'])} (no news for 7+ days)")
    o = outreach.summary()["counts"]
    if o.get("draft"):
        lines.append(f"Outbox: {o['draft']} draft email(s) waiting for your Send (/outbox)")
    with db.connect() as conn:
        replies = conn.execute("SELECT COUNT(*) FROM outbox WHERE status = 'replied' AND replied_at >= ?",
                               ((date.today() - timedelta(days=1)).isoformat(),)).fetchone()[0]
    if replies:
        lines.append(f"📬 {replies} new reply(ies) from recruiters - check your email!")
    week = [e for e in happenings.list_events("upcoming")
            if e["starts_on"] and e["starts_on"] <= (date.today() + timedelta(days=7)).isoformat()][:3]
    if week:
        lines.append("\nThis week:")
        lines += [f"• {e['starts_on']} {e['title']}" for e in week]
    b = power.battery()
    if b and not b["plugged"] and b["percent"] <= 40:
        lines.append(f"\n🔋 Laptop battery {b['percent']}% - plug it in so JobBot keeps working.")
    return "\n".join(lines)
