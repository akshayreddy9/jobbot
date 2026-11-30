"""Load, check and save the master profile (profile.yaml)."""
import hashlib
import re
import shutil
from datetime import date

import yaml

from . import paths

REQUIRED_FIELDS = ["name", "email"]


class ProfileError(ValueError):
    """The profile has a problem the user needs to fix."""


def ensure_profile_file() -> None:
    """Create profile.yaml from the template on first run."""
    if not paths.PROFILE_PATH.exists():
        paths.PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(paths.PROFILE_TEMPLATE, paths.PROFILE_PATH)


def load_profile_text() -> str:
    ensure_profile_file()
    return paths.PROFILE_PATH.read_text(encoding="utf-8")


def parse_profile(text: str) -> dict:
    """Turn YAML text into a dict, with friendly errors."""
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark else ""
        raise ProfileError(f"The profile has a formatting mistake{where}. Check the indentation and colons.") from e
    if not isinstance(data, dict):
        raise ProfileError("The profile must be a list of 'field: value' lines.")
    missing = [f for f in REQUIRED_FIELDS if not str(data.get(f) or "").strip()]
    if missing:
        raise ProfileError(f"The profile is missing: {', '.join(missing)}")
    # No total_experience_years written at all: work it out from the job dates (the profile file is not changed).
    # A number the user DID write (even 0) is always kept: only they know which jobs count as full-time
    # experience (part-time or contract work during college usually doesn't).
    if data.get("total_experience_years") in (None, ""):
        computed = years_from_dates(data.get("experience") or [])
        if computed > 0:
            data["total_experience_years"] = computed
            data["_years_from_dates"] = True
    return data


def _month_index(value, end: bool) -> int | None:
    """'2022-04' -> months since year 0; '2022' -> Jan (start) or Dec (end); 'present' -> this month."""
    s = str(value or "").strip().lower()
    if s in ("present", "current", "now", "till date", "today"):
        t = date.today()
        return t.year * 12 + t.month - 1
    m = re.match(r"^(\d{4})(?:[-/.](\d{1,2}))?", s)
    if not m:
        return None
    month = int(m.group(2)) if m.group(2) else (12 if end else 1)
    return int(m.group(1)) * 12 + min(max(month, 1), 12) - 1


def years_from_dates(experience: list) -> float:
    """Total years worked from the experience dates (overlapping jobs counted once), rounded DOWN:
    whole years from 1 year up, one decimal below that. Never more than the dates show."""
    spans = []
    today = date.today().year * 12 + date.today().month - 1
    for e in experience:
        if not isinstance(e, dict):
            continue
        a, b = _month_index(e.get("start"), end=False), _month_index(e.get("end") or "present", end=True)
        if b is not None:
            b = min(b, today)                  # "end: 2026" must not count months that haven't happened yet
        if a is not None and b is not None and b >= a:
            spans.append((a, b + 1))
    months, last_end = 0, None
    for a, b in sorted(spans):
        if last_end is not None and a < last_end:
            a = last_end
        if b > a:
            months += b - a
            last_end = b if last_end is None else max(last_end, b)
    y = months / 12
    return float(int(y)) if y >= 1 else int(y * 10) / 10


def load_profile() -> dict:
    return parse_profile(load_profile_text())


def save_profile_text(text: str) -> dict:
    """Check the text is a valid profile, then save it. Returns the parsed profile."""
    data = parse_profile(text)
    # Keep one backup so a bad edit can be undone by hand
    if paths.PROFILE_PATH.exists():
        shutil.copyfile(paths.PROFILE_PATH, paths.PROFILE_PATH.with_suffix(".yaml.bak"))
    paths.PROFILE_PATH.write_text(text, encoding="utf-8")
    return data


def profile_version(text: str | None = None) -> str:
    """A short fingerprint of the profile. Changes whenever the profile changes.
    Used to know when cached AI results / resumes are out of date."""
    if text is None:
        text = load_profile_text()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
