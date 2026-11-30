"""Events board: hackathons, walk-in drives, meetups and other opportunities.

They come from two places:
  * added by hand in the dashboard (e.g. a walk-in you saw on a company page or a WhatsApp group),
  * RSS / Atom feeds YOU choose in Settings (many hackathon and event sites publish one).
JobBot does not scrape sites that don't offer a feed.
"""
import logging
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime
from email.utils import parsedate_to_datetime

import httpx

from . import db

log = logging.getLogger(__name__)
KINDS = ("hackathon", "walk-in", "event")


def guess_kind(text: str) -> str:
    t = (text or "").lower()
    if re.search(r"hack(athon|day|fest)", t):
        return "hackathon"
    if re.search(r"walk[- ]?in|hiring drive|recruitment drive|job fair|off[- ]?campus drive", t):
        return "walk-in"
    return "event"


def _key(title: str, starts_on: str | None, url: str) -> str:
    return "|".join([re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip(), starts_on or "", (url or "").lower()])


def add(title: str, kind: str = "", starts_on: str | None = None, organizer: str = "", location: str = "",
        url: str = "", notes: str = "", source: str = "manual") -> int | None:
    """Add one event. Returns its id, or None if it's already on the board."""
    title = (title or "").strip()
    if not title:
        raise ValueError("Give the event a title.")
    if starts_on:
        try:
            starts_on = date.fromisoformat(str(starts_on)[:10]).isoformat()
        except ValueError:
            raise ValueError("The date should look like 2026-12-05.") from None
    kind = kind if kind in KINDS else guess_kind(f"{title} {notes}")
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO happenings(kind, title, organizer, starts_on, location, url, source, notes, dedupe_key, added_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (kind, title[:200], organizer[:120], starts_on, location[:120], url[:500], source[:300], notes[:1000],
             _key(title, starts_on, url), db.now()))
        return cur.lastrowid if cur.rowcount else None


def delete(event_id: int) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM happenings WHERE id = ?", (event_id,))


def list_events(when: str = "upcoming") -> list[dict]:
    """when = upcoming (today or later, or no date yet) | past."""
    today = date.today().isoformat()
    if when == "past":
        sql = "SELECT * FROM happenings WHERE starts_on < ? ORDER BY starts_on DESC LIMIT 200"
    else:
        sql = "SELECT * FROM happenings WHERE starts_on IS NULL OR starts_on >= ? ORDER BY starts_on IS NULL, starts_on LIMIT 200"
    with db.connect() as conn:
        return [dict(r) for r in conn.execute(sql, (today,))]


def _text(el, *names) -> str:
    for n in names:
        found = el.find(n)
        if found is not None:
            return (found.text or found.get("href") or "").strip()
    return ""


def _parse_date(value: str) -> str | None:
    if not value:
        return None
    for parse in (lambda v: parsedate_to_datetime(v), lambda v: datetime.fromisoformat(v.replace("Z", "+00:00"))):
        try:
            return parse(value).date().isoformat()
        except Exception:
            continue
    return None


def parse_feed(xml_text: str) -> list[dict]:
    """Items from an RSS 2.0 or Atom feed: title, url, date, summary."""
    root = ET.fromstring(xml_text)
    atom = "{http://www.w3.org/2005/Atom}"
    items = []
    for it in root.iter("item"):                                   # RSS
        items.append({"title": _text(it, "title"), "url": _text(it, "link"),
                      "date": _parse_date(_text(it, "pubDate")), "summary": _text(it, "description")})
    for it in root.iter(f"{atom}entry"):                           # Atom
        link = it.find(f"{atom}link")
        items.append({"title": _text(it, f"{atom}title"), "url": link.get("href", "") if link is not None else "",
                      "date": _parse_date(_text(it, f"{atom}published", f"{atom}updated")),
                      "summary": _text(it, f"{atom}summary")})
    return [i for i in items if i["title"]]


def fetch_feeds(feeds: list[str]) -> dict:
    """Read every feed the user configured. Bad feeds are skipped with a warning."""
    added, warnings = 0, []
    for url in feeds or []:
        url = str(url).strip()
        if not url:
            continue
        try:
            resp = httpx.get(url, timeout=20, follow_redirects=True, headers={"User-Agent": "JobBot/0.1 (personal)"})
            resp.raise_for_status()
            for item in parse_feed(resp.text)[:50]:
                summary = re.sub(r"<[^>]+>", " ", item["summary"] or "")[:500]
                if add(item["title"], starts_on=item["date"], url=item["url"], notes=summary, source=url):
                    added += 1
        except (httpx.HTTPError, ET.ParseError, ValueError) as e:
            warnings.append(f"Skipped feed {url}: {e}")
            log.warning("feed %s: %s", url, e)
    return {"added": added, "warnings": warnings}


def as_text(rows: list[dict]) -> str:
    if not rows:
        return "No upcoming events. Add some in the Events tab, or add RSS feeds in Settings."
    icon = {"hackathon": "💻", "walk-in": "🚶", "event": "📅"}
    return "\n".join(f"{icon.get(r['kind'], '📅')} {r['starts_on'] or 'date?'} · {r['title']}"
                     + (f" · {r['location']}" if r["location"] else "") + (f"\n   {r['url']}" if r["url"] else "")
                     for r in rows[:12])
