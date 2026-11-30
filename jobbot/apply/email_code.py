"""Reading the security code a job site emails after you click Submit (optional).

Some sites (e.g. Greenhouse) email an 8-character "security code" that must be typed into the
form to finish the application. If the user turned this on in Settings, JobBot logs in to their
mailbox over IMAP with an *app password* (never the normal email password) and looks for that code.

Safety:
- The mailbox is opened READ-ONLY: nothing is marked as read, moved or deleted.
- Only emails that arrived after the user clicked "Confirm submit" are looked at.
- Only the code is used. Email contents are never saved or written to the log.
- The app password lives only in config.yaml on this computer and is never shown in the dashboard.
"""
import email
import html
import imaplib
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime

log = logging.getLogger(__name__)

# Folders to look in. Codes sometimes land in spam. Folders that don't exist are skipped.
FOLDERS = ["INBOX", '"[Gmail]/Spam"', "Junk", "Spam"]

# Words that show an email is about a security / verification code
CODE_EMAIL = re.compile(r"security code|verification code|one[- ]time (pass)?code|\botp\b|confirm(ation)? code|"
                        r"code to (verify|confirm|complete)", re.I)

# Common words that can follow "code" but are not the code itself
NOT_A_CODE = {"below", "field", "into", "your", "this", "that", "with", "from", "expires", "application",
              "security", "verification", "please", "paste", "enter", "copy", "minutes", "hours", "valid"}


class EmailCodeError(Exception):
    """A problem the user can fix (wrong password, IMAP turned off...). The message is shown in the dashboard."""


def settings(cfg: dict) -> dict:
    return cfg.get("email_code") or {}


def is_enabled(cfg: dict) -> bool:
    s = settings(cfg)
    return bool(s.get("enabled") and s.get("address") and s.get("app_password"))


def has_login(cfg: dict) -> bool:
    """An address + app password are saved (also used by the Outbox to send emails and spot replies)."""
    s = settings(cfg)
    return bool(s.get("address") and s.get("app_password"))


def _connect(s: dict) -> imaplib.IMAP4_SSL:
    server = (s.get("imap_server") or "imap.gmail.com").strip()
    try:
        box = imaplib.IMAP4_SSL(server, 993, timeout=20)
    except OSError as e:
        raise EmailCodeError(f"Couldn't reach the email server '{server}'. Check the server name and your internet.") from e
    try:
        # App passwords are often shown with spaces ("abcd efgh ijkl mnop"); the spaces are not part of it
        box.login(s["address"].strip(), re.sub(r"\s+", "", s["app_password"]))
    except imaplib.IMAP4.error as e:
        raise EmailCodeError("Email login failed. Check the email address and the app password "
                             "(it must be an app password, not your normal password).") from e
    return box


def test_connection(cfg: dict) -> str:
    """Log in, open the inbox read-only, log out. Returns a short message for the dashboard."""
    s = settings(cfg)
    if not (s.get("address") and s.get("app_password")):
        raise EmailCodeError("Enter your email address and app password first, then save.")
    box = _connect(s)
    try:
        status, data = box.select("INBOX", readonly=True)
        if status != "OK":
            raise EmailCodeError("Logged in, but couldn't open the inbox.")
        return f"Connected. JobBot can read the inbox of {s['address'].strip()} (read-only)."
    finally:
        _logout(box)


def _logout(box) -> None:
    try:
        box.logout()
    except Exception:
        pass


def _text_of(msg) -> str:
    """Subject + plain text of an email (HTML is turned into text)."""
    parts = [str(make_header(decode_header(msg.get("Subject", ""))))]
    for part in msg.walk():
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        try:
            body = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        if ctype == "text/html":
            body = re.sub(r"(?is)<(script|style).*?</\1>", " ", body)
            body = html.unescape(re.sub(r"<[^>]+>", " ", body))
        parts.append(body)
    return re.sub(r"\s+", " ", " ".join(parts))


def _looks_like_code(token: str) -> bool:
    if token.lower() in NOT_A_CODE or not 4 <= len(token) <= 12:
        return False
    if token.isdigit():
        return len(token) <= 8                         # e.g. 482913
    has_digit = any(c.isdigit() for c in token)
    mixed = any(c.isupper() for c in token[1:]) and any(c.islower() for c in token)
    return has_digit or mixed or token.isupper()       # e.g. Ab3xK9pQ, AbCdEfGh, QWERTY12


def find_code(text: str) -> str | None:
    """Pull the code out of an email's text, or None. Looks just after words like 'code'."""
    if not CODE_EMAIL.search(text):
        return None
    candidates = []
    for m in re.finditer(r"\b(code|otp|passcode)\b", text, re.I):
        after = text[m.end(): m.end() + 250]
        candidates += [t for t in re.findall(r"[A-Za-z0-9]+", after) if _looks_like_code(t)]
    # Prefer something with a digit in it: a name like "AKSHAY" in "Hi AKSHAY" is less likely to be the code
    with_digit = [t for t in candidates if any(c.isdigit() for c in t)]
    return (with_digit or candidates or [None])[0]


def _recent_codes(box, since: datetime) -> list[tuple[datetime, str]]:
    """(arrival time, code) for code emails that arrived after `since`, in every folder we can open."""
    found = []
    day = (since - timedelta(days=1)).strftime("%d-%b-%Y")   # IMAP can only search by day
    for folder in FOLDERS:
        try:
            if box.select(folder, readonly=True)[0] != "OK":
                continue
            status, data = box.search(None, "SINCE", day)
        except imaplib.IMAP4.error:
            continue
        if status != "OK" or not data or not data[0]:
            continue
        for num in data[0].split()[-15:]:                     # only the newest few emails
            # BODY.PEEK reads without marking the email as read
            status, msg_data = box.fetch(num, "(BODY.PEEK[])")
            if status != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            try:
                when = parsedate_to_datetime(msg.get("Date"))
                when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
            except Exception:
                continue
            if when < since - timedelta(seconds=60):          # allow a little clock difference
                continue
            code = find_code(_text_of(msg))
            if code:
                found.append((when, code))
    found.sort()
    return found


def wait_for_code(cfg: dict, since: datetime, skip: set[str], should_stop, timeout: int = 150) -> str | None:
    """Check the mailbox every few seconds until a new code arrives (newest first).
    `skip` = codes already tried. `should_stop()` returning True ends the wait early. None = no code found."""
    s = settings(cfg)
    deadline = time.time() + timeout
    box = _connect(s)
    try:
        while time.time() < deadline and not should_stop():
            for _when, code in reversed(_recent_codes(box, since)):
                if code not in skip:
                    log.info("found an emailed security code")   # never log the code or the email itself
                    return code
            for _ in range(10):                                   # wait ~5 s, but stop quickly if asked
                if should_stop():
                    return None
                time.sleep(0.5)
    finally:
        _logout(box)
    return None
