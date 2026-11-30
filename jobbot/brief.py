"""A short brief for one job: what they want, how you fit, gaps, and things to watch out for.

The core brief is built WITHOUT AI from the job posting and your profile, so it is always available
and never invents anything. With AI turned on, a 2-3 line "how to pitch yourself" is added; it goes
through the same fabrication check as resumes (only facts from your profile survive).
"""
import re

from pydantic import BaseModel

from . import ai
from .ai.cache import cached_generate_json
from .jd import analyse, years_required
from .jobs import get_job, make_vocab
from .profile import load_profile, profile_version
from .resume.tailor import years
from .resume.validator import Validator
from .scoring import find_deal_breakers

# Lines in a posting that are worth pointing out, with a label
WATCH = [
    ("Work mode", r"\b(remote|hybrid|on[- ]?site|work from office|wfo|in[- ]office)\b"),
    ("Shift", r"\b(night shift|rotational shift|us shift|uk shift|shift timings?|24x7)\b"),
    ("Bond / notice", r"\b(bond|service agreement|notice period|immediate joiner|join immediately)\b"),
    ("Visa / location", r"\b(visa|sponsorship|work authori[sz]ation|relocat\w*|must be located)\b"),
    ("Pay", r"(₹|\bINR\b|\bLPA\b|\bCTC\b|\$\s?\d|\bsalary\b|\bcompensation\b|\bstipend\b)"),
    ("AI use policy", r"\b(use of ai|ai tools?|generative ai|chatgpt|copilot)\b.{0,80}\b(interview|assessment|application|not allowed|prohibit|ban)"),
    ("Assessment", r"\b(online assessment|coding test|take[- ]home|hackerrank|codility|assignment)\b"),
]


class PitchOut(BaseModel):
    pitch: str = ""                 # 2-3 sentences: how to pitch yourself for this job
    prepare: list[str] = []         # topics to brush up on before an interview


def _sentences_with(text: str, pattern: str, limit: int = 2) -> list[str]:
    found = []
    for line in re.split(r"(?<=[.!?])\s+|\n", text or ""):
        line = line.strip(" •-*\t")
        if line and re.search(pattern, line, re.I) and line not in found:
            found.append(line[:220])
        if len(found) >= limit:
            break
    return found


def build_brief(job_id: int, use_ai: bool = False, force: bool = False) -> dict:
    job = get_job(job_id)
    profile = load_profile()
    vocab = make_vocab(profile)
    info = analyse(job["title"], job["description"], vocab, company=job["company"])
    asked_years = years_required(job["description"])
    my_years = years(profile)

    if asked_years is None:
        experience = f"The posting doesn't say how many years. You have about {my_years:g}."
    elif my_years + 0.25 >= asked_years:
        experience = f"They ask for {asked_years}+ years; you have about {my_years:g}. ✓"
    else:
        experience = (f"They ask for {asked_years}+ years; you have about {my_years:g}. That's a stretch, so be honest "
                      "if a form asks whether you meet it.")

    watch = []
    for label, pattern in WATCH:
        for s in _sentences_with(job["description"], pattern):
            watch.append({"label": label, "text": s})
    for b in find_deal_breakers(job["title"], job["description"], profile):
        watch.insert(0, {"label": "Deal-breaker", "text": f"The posting mentions '{b}', which is on your deal-breaker list."})

    brief = {
        "job_id": job_id,
        "title": job["title"],
        "company": job["company"],
        "location": job.get("location") or "",
        "fit_score": job.get("fit_score"),
        "fit_label": job.get("fit_label"),
        "level": info["experience_level"],
        "experience": experience,
        "you_have": job.get("matched_skills") or [],
        "gaps": job.get("missing_skills") or [],
        "top_keywords": info["keywords"],
        "watch_out": watch[:10],
        "pitch": "",
        "prepare": [],
    }

    provider = ai.get_provider()
    if use_ai and provider.name != "demo":
        prompt = (
            f"JOB: {job['title']} at {job['company']}\nWANTS: {', '.join(info['required_skills'][:12])}\n"
            f"CANDIDATE HAS: {', '.join(brief['you_have'][:12])}\nCANDIDATE LACKS: {', '.join(brief['gaps'][:10])}\n"
            f"CANDIDATE HEADLINE: {profile.get('headline', '')}; about {my_years:g} years.\n"
            "TASK: JSON {\"pitch\": \"2-3 sentences the candidate could use to pitch themselves, using ONLY what they have\", "
            "\"prepare\": [\"3-5 short topics to revise before an interview for this job\"]}"
        )
        raw = cached_generate_json(provider, "brief", prompt, "You are a careful career coach. Never invent facts.",
                                   PitchOut, job_id, profile_version(), force)
        v = Validator(profile, vocab)
        brief["pitch"] = v.free_text(raw.get("pitch", ""), "Pitch")
        brief["prepare"] = [str(p)[:120] for p in (raw.get("prepare") or [])][:5]   # topics to study, not claims
    return brief


def as_text(b: dict) -> str:
    """Plain text for Telegram."""
    lines = [f"{b['title']} · {b['company']}" + (f" ({b['location']})" if b["location"] else ""),
             f"Fit {b['fit_score']} ({b['fit_label']}) · level: {b['level']}",
             f"Experience: {b['experience']}"]
    if b["you_have"]:
        lines.append("You have: " + ", ".join(b["you_have"][:10]))
    if b["gaps"]:
        lines.append("Gaps: " + ", ".join(b["gaps"][:10]))
    for w in b["watch_out"][:6]:
        lines.append(f"⚠ {w['label']}: {w['text']}")
    if b["pitch"]:
        lines.append("Pitch: " + b["pitch"])
    if b["prepare"]:
        lines.append("Revise: " + "; ".join(b["prepare"]))
    return "\n".join(lines)
