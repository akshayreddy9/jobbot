"""Role playbooks (playbooks/*.yaml): how to tailor a resume for a type of job."""
import logging
import re
from functools import lru_cache

import yaml

from . import paths

log = logging.getLogger(__name__)
DEFAULT = "fresher-general"


@lru_cache(maxsize=1)
def load_playbooks() -> dict[str, dict]:
    books = {}
    for f in sorted(paths.PLAYBOOK_DIR.glob("*.yaml")):
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            data.setdefault("name", f.stem)
            data.setdefault("section_order", ["summary", "skills", "experience", "projects", "education", "certifications"])
            data.setdefault("keyword_bank", [])
            data.setdefault("title_keywords", [])
            data.setdefault("one_page_until_years", 6)
            books[data["name"]] = data
        except yaml.YAMLError as e:
            log.warning("Skipping playbook %s: %s", f.name, e)
    return books


def get_playbook(name: str | None) -> dict:
    books = load_playbooks()
    return books.get(name or "") or books.get(DEFAULT) or next(iter(books.values()))


NON_SOFTWARE = {"digital-marketing", "sales-business-development"}   # every other playbook is a software/IT role


def _has_word(text: str, word: str) -> bool:
    """Whole-word match, so 'ios' doesn't match 'Studios' and 'qa' doesn't match 'Aqua'."""
    return re.search(r"(?<![a-z0-9])" + re.escape(word.lower()) + r"(?![a-z0-9])", text) is not None


def _title_hits(title: str, pb: dict) -> float:
    t = (title or "").lower()
    hits = sum(1 for k in pb.get("title_keywords", []) if _has_word(t, k))
    # Broad playbooks (software-engineer, fresher-general) count half, so a specific one wins a tie
    return hits * (0.5 if pb.get("generic") else 1)


def classify_title(title: str) -> str | None:
    """The role category for a job title (a playbook name), judged on the title only. None = not recognised."""
    best, best_score = None, 0.0
    for name, pb in load_playbooks().items():
        score = _title_hits(title, pb)
        if score > best_score:
            best, best_score = name, score
    return best


def categories() -> list[dict]:
    """All role categories for the dashboard: name, title, and whether it is a software/IT role."""
    return [{"name": n, "title": pb.get("title", n), "software": n not in NON_SOFTWARE}
            for n, pb in sorted(load_playbooks().items(), key=lambda kv: kv[1].get("title", kv[0]))]


def pick_playbook(title: str, description: str = "", profile: dict | None = None) -> str:
    """Choose the playbook whose title keywords (mostly) and keyword bank (a bit) match the job."""
    books = load_playbooks()
    text = (description or "").lower()
    best, best_score = None, 0.0
    for name, pb in books.items():
        score = 3 * _title_hits(title, pb)
        score += 0.2 * sum(1 for k in pb.get("keyword_bank", []) if k.lower() in text)
        if score > best_score:
            best, best_score = name, score
    if best and best_score >= 1:
        return best
    # Nothing obvious: fall back to the user's preferred roles
    for role in (profile or {}).get("preferred_roles") or []:
        for name, pb in books.items():
            if _title_hits(role, pb):
                return name
    return DEFAULT if DEFAULT in books else next(iter(books))
