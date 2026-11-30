"""Fit score 0-100, computed locally WITHOUT AI.

How it works (simple on purpose):
  * Find the skills the job asks for (required ones count 1.5x, playbook keywords count 2x).
  * Coverage = weight of the skills you have / weight of all skills asked for.
  * Score = 85% coverage + 15% "does the job title match a role you want".
Labels: fit >= 60, stretch >= 40, otherwise skip.
"""
import re

from .jd import analyse
from .skills import Vocabulary, norm, profile_skill_set

FIT, STRETCH = 60, 40


def label_for(score: int) -> str:
    return "fit" if score >= FIT else "stretch" if score >= STRETCH else "skip"


def title_matches(title: str, profile: dict, playbook: dict) -> bool:
    """Does the job title match a role the user said they want?"""
    t = (title or "").lower()
    roles = profile.get("preferred_roles") or []
    for role in roles:
        r = str(role).lower().strip()
        words = [w for w in r.split() if len(w) > 2]
        if r and (r in t or (words and all(w in t for w in words))):
            return True
    if roles:
        return False
    # No preferred roles in the profile: accept titles typical for the playbook matching the profile headline
    head = str(profile.get("headline") or "").lower()
    return any(k.lower() in t and k.lower() in head for k in playbook.get("title_keywords") or [])


def score_job(title: str, description: str, profile: dict, playbook: dict, vocab: Vocabulary) -> dict:
    info = analyse(title, description, vocab)
    have = profile_skill_set(profile, vocab)
    bank = {norm(k) for k in playbook.get("keyword_bank") or []}

    def weight(skill: str, required: bool) -> float:
        return (2.0 if skill in bank else 1.0) * (1.5 if required else 1.0)

    asked = [(s, True) for s in info["required_skills"]] + [(s, False) for s in info["nice_skills"]]
    total = sum(weight(s, r) for s, r in asked)
    got = sum(weight(s, r) for s, r in asked if s in have)
    coverage = got / total if total else 0.3   # no recognisable skills: weak evidence either way
    title_ok = title_matches(title, profile, playbook)
    score = round(85 * coverage + (15 if title_ok else 0))

    matched = [vocab.name(s) for s, _ in asked if s in have]
    missing = [vocab.name(s) for s, r in asked if s not in have and r]
    missing += [vocab.name(s) for s, r in asked if s not in have and not r]

    # Deal-breakers from the profile (e.g. "night shift", "bond"): always a skip, with a visible warning
    warnings = [f"Deal-breaker: {b}" for b in find_deal_breakers(title, description, profile)]
    if warnings:
        score = min(score, STRETCH - 1)
    return {
        "fit_score": max(0, min(100, score)),
        "fit_label": label_for(score),
        "matched_skills": matched,
        "missing_skills": missing,
        "warnings": warnings,
        "title_match": title_ok,
        "analysis": info,
    }


def find_deal_breakers(title: str, description: str, profile: dict) -> list[str]:
    text = f"{title}\n{description}".lower()
    found = []
    for b in profile.get("deal_breakers") or []:
        b = str(b).strip().lower()
        if b and re.search(r"(?<![a-z0-9])" + re.escape(b) + r"(?![a-z0-9])", text):
            found.append(b)
    return found
