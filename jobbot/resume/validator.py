"""The fabrication validator (hard rule 1: never invent facts).

The AI is allowed to reword, reorder, shorten and emphasise - nothing else. After every AI
generation we check its output in code:
  * every skill must already be in the profile           -> otherwise removed, listed as "missing"
  * every rewritten bullet must point at a real profile bullet (by id)
  * a rewritten bullet may not add numbers or skills that its original bullet / profile lacks
    -> otherwise we keep the user's original wording
  * employers, titles and dates are never taken from the AI at all - they come from the profile
  * summary / cover-note sentences with unknown numbers or skills are dropped
"""
import re

from ..skills import Vocabulary, norm, profile_skill_set, profile_text

NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")


def numbers_in(text: str) -> set[str]:
    return {n.replace(",", "") for n in NUMBER_RE.findall(text or "")}


def profile_numbers(profile: dict) -> set[str]:
    """Every number the user wrote anywhere in their profile (+ years of experience)."""
    nums = numbers_in(profile_text(profile))
    nums |= numbers_in(str(profile.get("total_experience_years") or ""))
    for e in profile.get("experience") or []:
        nums |= numbers_in(f"{e.get('start', '')} {e.get('end', '')}")
    for e in profile.get("education") or []:
        nums |= numbers_in(f"{e.get('start', '')} {e.get('end', '')} {e.get('grade', '')}")
    for c in profile.get("certifications") or []:
        nums |= numbers_in(str(c))
    # "4+ years" -> also allow "4"; small counting words like "1" in "one of" are common
    return nums | {"1"}


def fact_ids(profile: dict) -> dict[str, str]:
    """Give every profile bullet a stable id: e<job>.<bullet> and p<project>.<bullet>."""
    ids = {}
    for i, e in enumerate(profile.get("experience") or []):
        for j, b in enumerate(e.get("bullets") or []):
            ids[f"e{i}.{j}"] = str(b)
    for i, p in enumerate(profile.get("projects") or []):
        for j, b in enumerate(p.get("bullets") or []):
            ids[f"p{i}.{j}"] = str(b)
    return ids


class Validator:
    def __init__(self, profile: dict, vocab: Vocabulary):
        self.profile = profile
        self.vocab = vocab
        self.have = profile_skill_set(profile, vocab)
        self.numbers = profile_numbers(profile)
        self.facts = fact_ids(profile)
        self.removed: list[str] = []          # human-readable notes of what was taken out
        self.missing_skills: list[str] = []   # skills the AI wanted to add but the profile lacks

    # ---- helpers ----
    def _unknown_skills(self, text: str, allowed: set[str] | None = None) -> list[str]:
        allowed = self.have | (allowed or set())
        return [self.vocab.name(s) for s in self.vocab.find(text) if s not in allowed]

    def _note_missing(self, names):
        for n in names:
            if n not in self.missing_skills:
                self.missing_skills.append(n)

    # ---- checks ----
    def skills(self, skills: list) -> list[str]:
        out, seen = [], set()
        for s in skills or []:
            key = norm(str(s))
            if not key or key in seen:
                continue
            if key in self.have:
                out.append(self.vocab.name(key))
                seen.add(key)
            else:
                self.removed.append(f"Skill '{s}' (not in your profile)")
                self._note_missing([str(s)])
        return out

    def bullet(self, fact_id: str, text: str, prefix: str) -> str | None:
        """Return the bullet text to use, or None if the id is not a real fact of this entry."""
        original = self.facts.get(fact_id)
        if original is None or not fact_id.startswith(prefix):
            self.removed.append(f"A bullet that does not exist in your profile ({fact_id})")
            return None
        text = re.sub(r"\s+", " ", str(text or "")).strip().lstrip("•-* ").strip()
        if not text:
            return original
        new_numbers = numbers_in(text) - numbers_in(original)
        new_skills = [s for s in self.vocab.find(text) if s not in self.have]
        if new_numbers or new_skills:
            added = [f"number {n}" for n in sorted(new_numbers)] + [self.vocab.name(s) for s in new_skills]
            self.removed.append(f"Rewrite of \"{original[:60]}…\" added {', '.join(added)} - kept your original wording")
            self._note_missing([self.vocab.name(s) for s in new_skills])
            return original
        return text

    def entries(self, entries: list, kind: str, count: int) -> dict[int, list[str]]:
        """Validate the AI's experience/project list -> {index: [bullet texts]}."""
        out: dict[int, list[str]] = {}
        letter = "e" if kind == "experience" else "p"
        for entry in entries or []:
            try:
                i = int(entry.get("i"))
            except (TypeError, ValueError):
                self.removed.append(f"An {kind} entry without a valid number")
                continue
            if not 0 <= i < count:
                self.removed.append(f"{kind.title()} #{i} (does not exist in your profile)")
                continue
            bullets, used = out.setdefault(i, []), set()
            for b in entry.get("bullets") or []:
                fid = str(b.get("id") or "")
                if fid in used:
                    continue
                text = self.bullet(fid, b.get("text"), f"{letter}{i}.")
                if text:
                    bullets.append(text)
                    used.add(fid)
        return out

    def free_text(self, text: str, what: str, extra_allowed_words: set[str] | None = None) -> str:
        """Summary / cover note: drop any sentence with a number or skill not in the profile."""
        kept = []
        for sentence in re.split(r"(?<=[.!?])\s+", str(text or "").strip()):
            if not sentence:
                continue
            bad_nums = numbers_in(sentence) - self.numbers
            bad_skills = self._unknown_skills(sentence, extra_allowed_words)
            if bad_nums or bad_skills:
                added = [f"number {n}" for n in sorted(bad_nums)] + bad_skills
                self.removed.append(f"{what} sentence \"{sentence[:70]}…\" (mentions {', '.join(added)})")
                self._note_missing(bad_skills)
            else:
                kept.append(sentence)
        return " ".join(kept)
