"""Understand a job description locally (no AI): required / nice-to-have skills,
experience level and the top keywords an ATS is likely to look for."""
import re
from collections import Counter

from .skills import Vocabulary

REQUIRED_HEADINGS = ("requirement", "qualification", "must have", "must-have", "what you'll need", "what you will need",
                     "you have", "you bring", "skills", "who you are", "what we're looking for", "what we are looking for",
                     "experience", "responsibilit", "what you'll do", "what you will do", "the role", "about you")
NICE_HEADINGS = ("nice to have", "nice-to-have", "preferred", "bonus", "good to have", "plus if", "pluses",
                 "would be great", "desirable", "added advantage")

STOPWORDS = set("""a about above after again all also am an and any are as at be because been before being below between
both but by can could did do does doing down during each few for from further had has have having he her here hers
him his how i if in into is it its itself just me more most my no nor not now of off on once only or other our ours
out over own same she should so some such than that the their them then there these they this those through to too
under until up very was we were what when where which while who whom why will with would you your yours etc us
work working team teams role company job candidate candidates looking join including include ability strong
experience years year using use used across within based new well good great help make ensure across opportunity
skills skill knowledge understanding required requirements preferred plus must responsibilities day across business
people world environment support build building develop developing global part full time apply equal employer
fortune employers applicant applicants benefits disability disabilities veteran veterans gender race religion
accommodation accommodations privacy policy status please location remote hybrid office salary compensation range
every week weeks month months someone anyone everyone everything something believe first second screen members
member opportunities accelerate products platforms engineers solutions things today love passion passionate
exciting excited impact mission values culture together best fast high like want need needs really hard take
many much able more ship shipping always never least lots
""".split())


def _heading_kind(line: str) -> str | None:
    """Is this line a section heading like 'Requirements:' or 'Nice to have'? Returns required | nice | None."""
    raw = line.strip()
    low = raw.lower()
    # Bullet points and lines with numbers ("3+ years ...") are content, not headings
    if not low or low[0] in "-•*·▪◦" or re.search(r"\d", low) or len(low.split()) > 6:
        return None
    colon = low.endswith(":")
    low = low.rstrip(":").strip()
    for kind, phrases in (("nice", NICE_HEADINGS), ("required", REQUIRED_HEADINGS)):
        for h in phrases:
            # "Experience with Docker" is content, so generic words only count as exact/colon headings
            loose_ok = h not in ("experience", "skills", "you have", "the role", "about you")
            if (colon and h in low) or low == h or (loose_ok and low.startswith(h) and len(low.split()) <= 4):
                return kind
    return None


def _sections(text: str) -> list[tuple[str, str]]:
    """Split the JD into (kind, text) chunks where kind is required | nice | other."""
    chunks: list[tuple[str, list[str]]] = [("other", [])]
    for line in (text or "").splitlines():
        kind = _heading_kind(line)
        if kind:
            chunks.append((kind, []))
        else:
            chunks[-1][1].append(line)
    return [(kind, "\n".join(lines)) for kind, lines in chunks if lines]


def years_required(text: str) -> int | None:
    """Smallest 'N years' figure mentioned, e.g. '3-5 years of experience' -> 3."""
    found = [int(m.group(1)) for m in re.finditer(r"(\d{1,2})\s*\+?\s*(?:-|–|to)?\s*(?:\d{1,2})?\s*\+?\s*years?", text or "", re.I)]
    found = [n for n in found if n <= 25]
    return min(found) if found else None


def experience_level(title: str, text: str) -> str:
    t = (title or "").lower()
    if any(w in t for w in ("intern", "trainee", "fresher", "graduate", "entry")):
        return "entry"
    if any(w in t for w in ("principal", "staff", "lead", "head", "director", "architect")):
        return "lead"
    if "senior" in t or "sr." in t or "sr " in t:
        return "senior"
    years = years_required(text)
    if years is None:
        return "mid"
    return "entry" if years <= 1 else "mid" if years <= 4 else "senior" if years <= 8 else "lead"


def analyse(title: str, description: str, vocab: Vocabulary, company: str = "") -> dict:
    """Everything the resume builder and scorer need to know about a job.
    `company` is left out of the keywords: a job ad repeats its own company name, but a resume
    isn't expected to contain it."""
    required: Counter = Counter()
    nice: Counter = Counter()
    any_section = False
    for kind, chunk in _sections(description):
        found = vocab.find(chunk)
        if kind == "nice":
            nice.update(found)
            any_section = True
        else:
            required.update(found)
            any_section = any_section or kind == "required"
    required.update(vocab.find(title))
    nice_only = [k for k in nice if k not in required]

    # Top keywords: skills first (by how often they appear), then other frequent words
    company_words = set(re.findall(r"[a-z0-9]+", (company or "").lower()))
    weighted = Counter({k: v * 2 for k, v in required.items()})
    weighted.update({k: v for k, v in nice.items()})
    keywords = [k for k, _ in weighted.most_common(20) if k.lower() not in company_words][:15]
    if len(keywords) < 15:
        # rstrip: "process." at the end of a sentence is the word "process" (keeps "node.js", "c++")
        tokens = (t.rstrip(".-") for t in re.findall(r"[a-z][a-z+#.\-]{3,}", (description or "").lower()))
        words = Counter(w for w in tokens if len(w) >= 4 and w not in STOPWORDS and w not in company_words
                        and not any(w in k for k in keywords))
        for w, n in words.most_common(40):
            if n < 2 or len(keywords) >= 15:
                break
            keywords.append(w)

    return {
        "required_skills": list(required),
        "nice_skills": nice_only,
        "experience_level": experience_level(title, description),
        "years_required": years_required(description),
        "keywords": keywords,
        "had_sections": any_section,
    }
