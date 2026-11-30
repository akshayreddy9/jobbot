"""Help with written application questions ("Why do you want to join us?", "Hardest bug you fixed?").

JobBot gives an ANGLE and the REAL FACTS from your profile that fit the question, plus a short
example. The example is only a starting point: write the final answer in your own words.
Many companies reject answers that read as AI-written, and the story has to be yours in an interview.
Everything goes through the fabrication check, so nothing that isn't in your profile is suggested.
"""
import re

from pydantic import BaseModel

from . import ai
from .ai.json_utils import generate_json
from .jobs import get_job, make_vocab
from .profile import load_profile
from .resume.validator import Validator, fact_ids


class CoachOut(BaseModel):
    angle: str = ""                 # the story / point to make, in one or two sentences
    fact_ids: list[str] = []        # ids of profile facts to use (e.g. "e0.2")
    example: str = ""               # a short example answer (to rewrite in your own words)
    avoid: list[str] = []           # common mistakes for this question


def _relevant_facts(question: str, profile: dict, vocab, limit: int = 4) -> list[tuple[str, str]]:
    """Profile facts sharing the most words/skills with the question (no AI)."""
    q_words = {w for w in re.findall(r"[a-z]{4,}", question.lower())}
    q_skills = set(vocab.find(question))
    scored = []
    for fid, text in fact_ids(profile).items():
        words = set(re.findall(r"[a-z]{4,}", text.lower()))
        score = 2 * len(q_skills & set(vocab.find(text))) + len(q_words & words) + (1 if re.search(r"\d", text) else 0)
        scored.append((score, fid, text))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [(fid, text) for _s, fid, text in scored[:limit]]


def coach(question: str, job_id: int | None = None) -> dict:
    question = (question or "").strip()
    if len(question) < 5:
        raise ValueError("Type the question you need help with.")
    profile = load_profile()
    vocab = make_vocab(profile)
    facts = fact_ids(profile)
    job = get_job(job_id) if job_id else None
    std = {k: v for k, v in (profile.get("standard_answers") or {}).items() if v}

    provider = ai.get_provider()
    if provider.name == "demo":
        picked = _relevant_facts(question, profile, vocab)
        return {
            "question": question,
            "angle": "Pick ONE real example below and tell it as a short story: situation, what you did, the result (with the number).",
            "facts": [t for _f, t in picked],
            "example": "",
            "avoid": ["Generic claims without an example", "Copy-pasting AI text: write it in your own words"],
            "used_ai": False,
        }

    prompt = (
        (f"JOB: {job['title']} at {job['company']}\n" if job else "")
        + f"QUESTION ON THE APPLICATION FORM: {question}\n"
        f"CANDIDATE FACTS (id: text): {facts}\n"
        f"CANDIDATE'S OWN STANDARD ANSWERS: {std}\n"
        "TASK: Help the candidate answer in their OWN words. JSON: {\"angle\": \"1-2 sentences: what point/story to make\", "
        "\"fact_ids\": [\"ids of the 1-3 facts that best support it\"], \"example\": \"a 60-word example using only those facts\", "
        "\"avoid\": [\"2-3 mistakes to avoid\"]}"
    )
    raw = generate_json(provider, prompt, "You are a career coach. Use only the candidate's facts. Never invent.", CoachOut)
    v = Validator(profile, vocab)
    chosen = [facts[i] for i in raw.get("fact_ids") or [] if i in facts][:3]
    if not chosen:
        chosen = [t for _f, t in _relevant_facts(question, profile, vocab, 3)]
    return {
        "question": question,
        "angle": v.free_text(raw.get("angle", ""), "Angle"),
        "facts": chosen,
        "example": v.free_text(raw.get("example", ""), "Example"),
        "avoid": [str(a)[:120] for a in raw.get("avoid") or []][:3],
        "used_ai": True,
    }


def as_text(c: dict) -> str:
    lines = [f"Q: {c['question']}"]
    if c["angle"]:
        lines.append(f"Angle: {c['angle']}")
    if c["facts"]:
        lines.append("Your real examples to use:\n" + "\n".join(f"• {f}" for f in c["facts"]))
    if c["example"]:
        lines.append(f"Example (rewrite in your own words): {c['example']}")
    if c["avoid"]:
        lines.append("Avoid: " + "; ".join(c["avoid"]))
    return "\n".join(lines)
