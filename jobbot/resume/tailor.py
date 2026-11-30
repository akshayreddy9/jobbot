"""Turn (profile + job) into tailored resume content, a cover note and screening answers.

Two ways, same result shape:
  * with AI   - short structured prompt, strict JSON, then the fabrication validator
  * without AI (demo mode / "Build without AI") - simple keyword-based ranking
Employers, titles, dates, education and contact details always come straight from the profile.
"""
import json
import re

from pydantic import BaseModel

from ..skills import Vocabulary, norm, profile_skill_list
from .validator import Validator

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


# ---------------- AI output schemas ----------------
class BulletOut(BaseModel):
    id: str
    text: str = ""


class EntryOut(BaseModel):
    i: int
    bullets: list[BulletOut] = []


class TailorOut(BaseModel):
    summary: str = ""
    skills: list[str] = []
    experience: list[EntryOut] = []
    projects: list[EntryOut] = []


class CoverOut(BaseModel):
    cover_note: str = ""
    answers: dict[str, str] = {}


# ---------------- small helpers ----------------
def years(profile: dict) -> float:
    try:
        return float(profile.get("total_experience_years") or 0)
    except (TypeError, ValueError):
        return 0.0


def fmt_date(value) -> str:
    s = str(value or "").strip()
    if s.lower() in ("present", "current", "now", ""):
        return "Present" if s else ""
    m = re.match(r"^(\d{4})-(\d{1,2})", s)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{MONTHS[int(m.group(2)) - 1]} {m.group(1)}"
    return s


def date_range(entry: dict) -> str:
    start, end = fmt_date(entry.get("start")), fmt_date(entry.get("end"))
    return f"{start} – {end}" if start and end else start or end


def choose_template(profile: dict) -> str:
    y = years(profile)
    return "fresher" if y < 1.5 else "experienced" if y < 8 else "senior"


def page_limit(profile: dict, playbook: dict, template: str) -> int:
    if template == "fresher":
        return 1
    return 1 if years(profile) < float(playbook.get("one_page_until_years", 6)) else 2


def relevance(text: str, keywords: list[str], vocab: Vocabulary) -> int:
    found = vocab.find(text)
    low = text.lower()
    return sum(3 if norm(k) in found else (1 if k.lower() in low else 0) for k in keywords)


def bullet_limits(max_pages: int) -> tuple[int, int]:
    """(bullets for the most recent job, bullets for older jobs)"""
    return (5, 3) if max_pages == 1 else (6, 4)


# ---------------- prompts ----------------
SYSTEM = (
    "You tailor resumes. You may reword, reorder, shorten and emphasise the FACTS. "
    "You must NEVER add a skill, tool, employer, job title, date, number, metric or project that is not in the FACTS. "
    "If the job wants something the FACTS don't have, leave it out. Answer with strict JSON only."
)


def facts_for_prompt(profile: dict) -> dict:
    return {
        "headline": profile.get("headline", ""),
        "years_experience": profile.get("total_experience_years", ""),
        "skills": profile_skill_list(profile),
        "experience": [
            {"i": i, "title": e.get("title"), "company": e.get("company"),
             "bullets": [{"id": f"e{i}.{j}", "text": str(b)} for j, b in enumerate(e.get("bullets") or [])]}
            for i, e in enumerate(profile.get("experience") or [])
        ],
        "projects": [
            {"i": i, "name": p.get("name"), "tools": p.get("tools") or [],
             "bullets": [{"id": f"p{i}.{j}", "text": str(b)} for j, b in enumerate(p.get("bullets") or [])]}
            for i, p in enumerate(profile.get("projects") or [])
        ],
    }


def tailor_prompt(job: dict, info: dict, playbook: dict, profile: dict, max_pages: int) -> str:
    recent, older = bullet_limits(max_pages)
    patterns = "; ".join(playbook.get("bullet_patterns") or [])
    return f"""JOB: {job['title']} at {job['company']}
REQUIRED SKILLS: {', '.join(info['required_skills'][:15]) or '-'}
NICE TO HAVE: {', '.join(info['nice_skills'][:10]) or '-'}
TOP KEYWORDS: {', '.join(info['keywords'])}
BULLET STYLE: {patterns}

FACTS (the ONLY information you may use):
{json.dumps(facts_for_prompt(profile), ensure_ascii=False)}

TASK: tailor the resume for this job. Return JSON exactly like:
{{"summary": "2-3 sentences, max 60 words",
 "skills": ["skills from FACTS, most relevant to the job first"],
 "experience": [{{"i": 0, "bullets": [{{"id": "e0.0", "text": "reworded bullet"}}]}}],
 "projects": [{{"i": 0, "bullets": [{{"id": "p0.0", "text": "reworded bullet"}}]}}]}}
RULES:
- Each bullet must keep its fact "id" and every number exactly as in that fact.
- Use job keywords only where the fact already supports them. Start bullets with a strong action verb.
- Aim to cover 90%+ of TOP KEYWORDS, but ONLY with keywords the FACTS truthfully support: list every matching
  skill from FACTS, keep the exact keyword wording when rewording a bullet that contains it, and prefer bullets
  and projects that contain job keywords.
- Up to {recent} bullets for experience i=0 and {older} for others, most relevant first. Include every experience entry.
- Pick at most 2 projects that best fit the job (or none if irrelevant).
- Do not mention {job['company']} or any company not in FACTS in the summary."""


def cover_prompt(job: dict, info: dict, profile: dict, content: dict) -> str:
    highlights = [b for e in content["experience"][:2] for b in e["bullets"][:2]]
    std = {k: v for k, v in (profile.get("standard_answers") or {}).items() if v}
    return f"""JOB: {job['title']} at {job['company']}
KEY SKILLS WANTED: {', '.join(info['required_skills'][:10])}
CANDIDATE FACTS: name {profile.get('name')}; headline "{profile.get('headline', '')}"; {profile.get('total_experience_years', '')} years experience;
skills {', '.join(content['skills'][:12])}; highlights: {json.dumps(highlights, ensure_ascii=False)}
CANDIDATE'S OWN ANSWERS: {json.dumps(std, ensure_ascii=False)}

TASK: Return JSON:
{{"cover_note": "max 150 words, friendly and specific, first person, no placeholders",
 "answers": {{"Tell us about yourself": "...", "Why do you want to join {job['company']}?": "...",
             "Why are you looking for a change?": "...", "What are your key strengths?": "..."}}}}
RULES: use only the facts above; base answers on the candidate's own answers where given; each answer max 80 words."""


# ---------------- assembling the final content ----------------
def ordered_skills(chosen: list[str], profile: dict, info: dict, vocab: Vocabulary, limit: int = 24) -> list[str]:
    """Chosen skills first, then job skills the user really lists, then the rest of the user's skills.
    `chosen` must already be validated. A job skill the user doesn't have is never added."""
    mine = profile_skill_list(profile)
    mine_keys = {norm(s) for s in mine}
    job_and_mine = [s for s in info["required_skills"] + info["nice_skills"] if s in mine_keys]
    out, seen = [], set()
    for s in [*chosen, *job_and_mine, *mine]:
        key = norm(s)
        if key and key not in seen:
            seen.add(key)
            out.append(vocab.name(key))
    return out[:limit]


def summary_from_formula(profile: dict, playbook: dict, skills: list[str], best_bullet: str) -> str:
    role = str(profile.get("headline") or playbook.get("title") or "Professional").split("|")[0].strip()
    y = profile.get("total_experience_years") or ""
    formula = playbook.get("summary_formula") or "{role} with {years}+ years of experience in {top_skills}. {highlight}"
    if not y:
        formula = formula.replace(" with {years}+ years of experience in", " skilled in")
    highlight = best_bullet.rstrip(".") + "." if best_bullet else ""
    top = ", ".join(skills[:3])
    return formula.format(role=role, years=y, top_skills=top, highlight=highlight).strip()


def assemble(profile: dict, playbook: dict, template: str, max_pages: int, info: dict, vocab: Vocabulary,
             summary: str, skills: list[str], exp_bullets: dict[int, list[str]], proj_bullets: dict[int, list[str]],
             project_order: list[int] | None) -> dict:
    """Build the full resume content. Facts like company/title/dates come from the profile only."""
    recent, older = bullet_limits(max_pages)
    kw = info["keywords"]

    experience = []
    for i, e in enumerate(profile.get("experience") or []):
        originals = [str(b) for b in e.get("bullets") or []]
        bullets = exp_bullets.get(i) or sorted(originals, key=lambda b: -relevance(b, kw, vocab))
        experience.append({
            "title": e.get("title", ""), "company": e.get("company", ""), "location": e.get("location", ""),
            "dates": date_range(e), "bullets": bullets[: recent if i == 0 else older],
        })

    projects_all = profile.get("projects") or []
    if project_order is None:
        ranked = sorted(range(len(projects_all)),
                        key=lambda i: -relevance(json.dumps(projects_all[i], ensure_ascii=False), kw, vocab))
        project_order = ranked[: 3 if template == "fresher" else 2]
    projects = []
    for i in project_order:
        p = projects_all[i]
        projects.append({
            "name": p.get("name", ""), "link": p.get("link", ""), "description": p.get("description", ""),
            "tools": p.get("tools") or [], "bullets": proj_bullets.get(i) or [str(b) for b in p.get("bullets") or []],
        })

    links = profile.get("links") or {}
    order = list(playbook.get("section_order") or [])
    if template == "fresher" and "education" in order and "experience" in order:
        order.remove("education")
        order.insert(order.index("experience"), "education")

    return {
        "template": template,
        "playbook": playbook.get("name"),
        "max_pages": max_pages,
        "section_order": order,
        "header": {
            "name": profile.get("name", ""), "headline": profile.get("headline", ""),
            "email": profile.get("email", ""), "phone": str(profile.get("phone", "")), "city": profile.get("city", ""),
            # "https://www.linkedin.com/in/x" -> "linkedin.com/in/x" (shorter, still a working link for recruiters)
            "links": [re.sub(r"^https?://(www\.)?", "", str(v)).rstrip("/") for v in links.values() if v]
                     if isinstance(links, dict) else [],
        },
        "summary": summary,
        "skills": skills,
        "experience": experience,
        "projects": projects,
        "education": [
            {"degree": e.get("degree", ""), "institution": e.get("institution", ""),
             "years": " – ".join(str(x) for x in (e.get("start"), e.get("end")) if x), "grade": e.get("grade", "")}
            for e in profile.get("education") or []
        ],
        "certifications": [
            (f"{c.get('name')} ({c.get('year')})" if c.get("year") else str(c.get("name")))
            if isinstance(c, dict) else str(c)
            for c in profile.get("certifications") or []
        ],
        "languages": [str(x) for x in profile.get("languages_spoken") or []],
    }


def tailor_local(profile: dict, playbook: dict, template: str, max_pages: int, info: dict, vocab: Vocabulary) -> dict:
    """No-AI tailoring: rank real bullets/skills by how well they match the job keywords."""
    have = {norm(s) for s in profile_skill_list(profile)}
    chosen = [vocab.name(s) for s in info["required_skills"] + info["nice_skills"] if s in have]
    skills = ordered_skills(chosen, profile, info, vocab)
    content = assemble(profile, playbook, template, max_pages, info, vocab, "", skills, {}, {}, None)
    best = content["experience"][0]["bullets"][0] if content["experience"] and content["experience"][0]["bullets"] else ""
    content["summary"] = summary_from_formula(profile, playbook, skills, best)
    return content


def tailor_with_ai(raw: dict, profile: dict, playbook: dict, template: str, max_pages: int, info: dict,
                   vocab: Vocabulary) -> tuple[dict, Validator]:
    """Validate the AI's JSON and build the final content from it."""
    v = Validator(profile, vocab)
    skills = ordered_skills(v.skills(raw.get("skills")), profile, info, vocab)
    exp = v.entries(raw.get("experience"), "experience", len(profile.get("experience") or []))
    proj = v.entries(raw.get("projects"), "project", len(profile.get("projects") or []))
    project_order = [i for i in proj] if raw.get("projects") is not None and proj else None
    summary = v.free_text(raw.get("summary", ""), "Summary")
    content = assemble(profile, playbook, template, max_pages, info, vocab, summary, skills, exp, proj, project_order)
    if not content["summary"]:
        best = content["experience"][0]["bullets"][0] if content["experience"] and content["experience"][0]["bullets"] else ""
        content["summary"] = summary_from_formula(profile, playbook, skills, best)
    return content, v


# ---------------- cover note + screening answers ----------------
def fixed_answers(profile: dict) -> dict[str, str]:
    """Answers taken directly from the profile (no AI)."""
    out = {}
    if profile.get("total_experience_years") not in (None, ""):
        out["Total years of experience"] = str(profile["total_experience_years"])
    if profile.get("notice_period"):
        out["Notice period"] = str(profile["notice_period"])
    if profile.get("work_authorization"):
        out["Work authorisation"] = str(profile["work_authorization"])
    if profile.get("expected_ctc"):
        out["Expected CTC"] = str(profile["expected_ctc"])
    if profile.get("current_ctc"):
        out["Current CTC"] = str(profile["current_ctc"])
    reloc = (profile.get("standard_answers") or {}).get("willing_to_relocate")
    if reloc:
        out["Willing to relocate?"] = str(reloc)
    return out


def trim_words(text: str, limit: int = 150) -> str:
    words = text.split()
    if len(words) <= limit:
        return text.strip()
    cut = " ".join(words[:limit])
    end = max(cut.rfind("."), cut.rfind("!"))
    return cut[: end + 1] if end > len(cut) // 2 else cut + "…"


def cover_local(job: dict, profile: dict, content: dict) -> tuple[str, dict]:
    std = profile.get("standard_answers") or {}
    exp = content["experience"][0] if content["experience"] else None
    best = exp["bullets"][0] if exp and exp["bullets"] else ""
    skills = ", ".join(content["skills"][:4])
    role = str(profile.get("headline") or "").split("|")[0].strip() or "professional"
    y = profile.get("total_experience_years")
    intro = f"I'm a {role}" + (f" with {y}+ years of experience" if y else "") + "."
    recent = f" Most recently at {exp['company']}, I {best[0].lower() + best[1:].rstrip('.')}." if best else ""
    note = (f"Dear Hiring Team,\n\nI'm excited to apply for the {job['title']} role at {job['company']}. "
            f"{intro}{recent} I'd love to bring my experience with {skills} to your team.\n\n"
            f"Thank you for your time,\n{profile.get('name', '')}")
    answers = {
        "Tell us about yourself": content["summary"],
        f"Why do you want to join {job['company']}?": str(std.get("why_this_company") or
            f"The {job['title']} role matches my experience with {skills}, and I'd like to contribute to {job['company']}'s work."),
        "Why are you looking for a change?": str(std.get("why_looking_for_change") or ""),
        "What are your key strengths?": str(std.get("strengths") or ""),
    }
    return trim_words(note), {k: v for k, v in answers.items() if v}


def cover_from_ai(raw: dict, job: dict, profile: dict, vocab: Vocabulary, content: dict) -> tuple[str, dict, Validator]:
    v = Validator(profile, vocab)
    # The target company's name is fine to mention in a cover note
    note = v.free_text(raw.get("cover_note", ""), "Cover note")
    note = trim_words(note) if note else cover_local(job, profile, content)[0]
    answers = {}
    for q, a in (raw.get("answers") or {}).items():
        clean = v.free_text(a, "Answer")
        if clean:
            answers[str(q)] = trim_words(clean, 80)
    if not answers:
        answers = cover_local(job, profile, content)[1]
    return note, answers, v
