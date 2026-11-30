"""Build, edit, regenerate and approve tailored resumes for a job (Phase 3 steps 1-9)."""
import json
import logging
import re
from pathlib import Path

from .. import ai, db, paths
from ..ai.cache import cached_generate_json
from ..jd import analyse
from ..jobs import get_job, set_stage
from ..playbooks import get_playbook, load_playbooks
from ..profile import load_profile, profile_version
from ..skills import build_vocabulary, norm, profile_skill_set, profile_text
from . import tailor
from .render import ats_score, keywords_not_in, render_pdf, resume_text

log = logging.getLogger(__name__)

# The ATS keyword match JobBot aims for. It is reached only with TRUE keywords (hard rule 1):
# if the job wants skills you don't have, the dashboard shows the best honest score instead.
TARGET_ATS = 90


# ---------- raising the ATS score honestly ----------
def _contains(text: str, keyword: str, vocab) -> bool:
    return not keywords_not_in(text, [keyword], vocab)


def _similar(a: str, b: str) -> bool:
    """Two bullets about the same fact (e.g. the AI's rewording and the original)."""
    wa, wb = set(re.findall(r"[a-z0-9]+", a.lower())), set(re.findall(r"[a-z0-9]+", b.lower()))
    return len(wa & wb) >= 0.6 * max(1, min(len(wa), len(wb)))


def boost_keywords(content: dict, profile: dict, info: dict, vocab) -> list[str]:
    """Put every job keyword that is TRUE for the user onto the resume. Returns what was added.

    Only real facts from the profile are used, never new text:
      1. a skill the user has      -> moved to the front of the skills list (so page-trimming keeps it)
      2. a profile bullet that has it -> that bullet (original wording) goes onto the resume
      3. a profile project that has it -> that project is shown
    """
    keywords = info["keywords"]
    have = profile_skill_set(profile, vocab)
    recent_limit, older_limit = tailor.bullet_limits(int(content.get("max_pages") or 2))
    project_limit = 3 if content.get("template") == "fresher" else 2
    hits = lambda text: sum(1 for k in keywords if _contains(text, k, vocab))
    added: list[str] = []

    for keyword in keywords_not_in(resume_text(content), keywords, vocab):
        key = norm(keyword)
        # 1) a skill the user really has
        if key in have and vocab.name(key):
            name = vocab.name(key)
            content["skills"] = [name] + [s for s in content["skills"] if norm(s) != key]
            added.append(name)
            continue
        # 2) a real bullet from the profile's experience
        placed = False
        for i, entry in enumerate((profile.get("experience") or [])[: len(content["experience"])]):
            original = next((str(b) for b in entry.get("bullets") or [] if _contains(str(b), keyword, vocab)), None)
            if original is None:
                continue
            bullets = content["experience"][i]["bullets"]
            same = next((j for j, cur in enumerate(bullets) if _similar(cur, original)), None)
            if same is not None:
                bullets[same] = original          # the original wording still has the keyword
            else:
                bullets.insert(min(1, len(bullets)), original)   # near the top, so trimming keeps it
                limit = recent_limit if i == 0 else older_limit
                while len(bullets) > limit:       # drop the bullet with the fewest job keywords
                    drop = min((j for j in range(len(bullets)) if bullets[j] != original),
                               key=lambda j: (hits(bullets[j]), -j))
                    bullets.pop(drop)
            added.append(keyword)
            placed = True
            break
        if placed:
            continue
        # 3) a project from the profile that isn't on the resume yet
        shown = {p["name"] for p in content["projects"]}
        for p in profile.get("projects") or []:
            if p.get("name") in shown or not _contains(json.dumps(p, ensure_ascii=False), keyword, vocab):
                continue
            new = {"name": p.get("name", ""), "link": p.get("link", ""), "description": p.get("description", ""),
                   "tools": p.get("tools") or [], "bullets": [str(b) for b in p.get("bullets") or []]}
            if len(content["projects"]) < project_limit:
                content["projects"].append(new)
            elif content["projects"]:
                weakest = min(range(len(content["projects"])),
                              key=lambda j: (hits(json.dumps(content["projects"][j], ensure_ascii=False)), -j))
                content["projects"][weakest] = new
            added.append(keyword)
            break
    return added


def order_by_keywords(content: dict, keywords: list[str], vocab) -> None:
    """Put bullets, projects and skills that contain job keywords first. Fitting the page cuts from the
    END of each list, so this makes sure trimming removes keyword-free lines, not keyword ones.
    (Sorting is stable: lines with the same number of keywords keep their order.)"""
    hits = lambda text: sum(1 for k in keywords if _contains(text, k, vocab))
    for entry in content["experience"]:
        entry["bullets"].sort(key=lambda b: -hits(b))
    for p in content["projects"]:
        p["bullets"].sort(key=lambda b: -hits(b))
    content["projects"].sort(key=lambda p: -hits(json.dumps(p, ensure_ascii=False)))
    content["skills"].sort(key=lambda s: -hits(s))


def best_possible_ats(profile: dict, info: dict, vocab) -> tuple[int, list[str]]:
    """The highest ATS score a TRUE resume can get, and the keywords that block more
    (things the job wants that are nowhere in the profile)."""
    keywords = info["keywords"]
    if not keywords:
        return 100, []
    text = profile_text(profile) + "\n" + ", ".join(vocab.name(k) for k in profile_skill_set(profile, vocab))
    blocked = keywords_not_in(text, keywords, vocab)
    return round(100 * (len(keywords) - len(blocked)) / len(keywords)), [vocab.name(k) for k in blocked]


def _clean(part: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", str(part or "")).strip("-")[:40] or "x"


def pdf_path_for(profile: dict, job: dict, version: int) -> Path:
    """output/resumes/<Name>_<Role>_<Company>.pdf (later versions get _v2, _v3...)."""
    name = f"{_clean(profile.get('name'))}_{_clean(job['title'])}_{_clean(job['company'])}"
    return paths.RESUME_DIR / (f"{name}.pdf" if version == 1 else f"{name}_v{version}.pdf")


def _row_to_resume(row) -> dict:
    r = dict(row)
    r["content"] = json.loads(r.pop("content_json"))
    for key in ("missing_keywords", "removed_items"):
        r[key] = json.loads(r[key] or "[]")
    r["screening_answers"] = json.loads(r["screening_answers"] or "{}")
    r["missing_skills"] = r["content"].get("_missing_skills", [])
    r["pages"] = r["content"].get("_pages")
    r["used_ai"] = r["content"].get("_used_ai", False)
    r["target_ats"] = TARGET_ATS
    r["best_ats"] = r["content"].get("_best_ats")                       # None for resumes made before this existed
    r["blocked_keywords"] = r["content"].get("_blocked_keywords", [])
    return r


def get_resume(resume_id: int) -> dict:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM resumes WHERE id = ?", (resume_id,)).fetchone()
    if not row:
        raise LookupError(f"Resume {resume_id} not found")
    return _row_to_resume(row)


def latest_resume(job_id: int) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM resumes WHERE job_id = ? ORDER BY version DESC LIMIT 1", (job_id,)).fetchone()
    return _row_to_resume(row) if row else None


def build_resume(job_id: int, force: bool = False, use_ai: bool = True) -> dict:
    """Make (or return the existing) tailored resume for a job."""
    profile = load_profile()
    pv = profile_version()
    if not force:
        existing = latest_resume(job_id)
        if existing and existing["profile_version"] == pv:
            return existing

    job = get_job(job_id)
    playbook = get_playbook(job.get("playbook"))
    vocab = build_vocabulary(profile, list(load_playbooks().values()))
    info = analyse(job["title"], job["description"], vocab, job["company"])   # step 1: understand the JD
    template = tailor.choose_template(profile)
    max_pages = tailor.page_limit(profile, playbook, template)

    provider = ai.get_provider()
    use_ai = use_ai and provider.name != "demo"
    removed: list[str] = []
    ai_missing: list[str] = []
    if use_ai:                                                          # step 3: AI tailoring
        raw = cached_generate_json(provider, "tailor", tailor.tailor_prompt(job, info, playbook, profile, max_pages),
                                   tailor.SYSTEM, tailor.TailorOut, job_id, pv, force)
        content, v = tailor.tailor_with_ai(raw, profile, playbook, template, max_pages, info, vocab)  # step 4
        removed += v.removed
        ai_missing += v.missing_skills
        raw_cover = cached_generate_json(provider, "cover", tailor.cover_prompt(job, info, profile, content),
                                         tailor.SYSTEM, tailor.CoverOut, job_id, pv, force)   # step 7
        cover, answers, v2 = tailor.cover_from_ai(raw_cover, job, profile, vocab, content)
        removed += v2.removed
        ai_missing += v2.missing_skills
    else:
        content = tailor.tailor_local(profile, playbook, template, max_pages, info, vocab)
        cover, answers = tailor.cover_local(job, profile, content)
    answers.update(tailor.fixed_answers(profile))

    # Skills the job asks for that you don't have (+ anything the validator removed)
    have = profile_skill_set(profile, vocab)
    missing = [vocab.name(s) for s in info["required_skills"] + info["nice_skills"] if s not in have]
    for m in ai_missing:
        if norm(m) not in {norm(x) for x in missing}:
            missing.append(m)

    with db.connect() as conn:
        version = (conn.execute("SELECT COALESCE(MAX(version), 0) FROM resumes WHERE job_id = ?", (job_id,)).fetchone()[0]) + 1
    pdf_path = pdf_path_for(profile, job, version)
    # Aim for TARGET_ATS: add every job keyword that is true for the user (twice: a swap can drop one)
    boosted = boost_keywords(content, profile, info, vocab)
    boosted += boost_keywords(content, profile, info, vocab)
    order_by_keywords(content, info["keywords"], vocab)                 # so fitting the page keeps keywords
    content, pages = render_pdf(content, pdf_path, info["keywords"], vocab)   # step 5 + 8
    score, missing_kw = ats_score(content, info["keywords"], vocab)    # step 6
    best, blocked = best_possible_ats(profile, info, vocab)
    if boosted:
        log.info("resume for job %s: added %d true keyword(s) to raise the ATS score", job_id, len(boosted))
    content.update({"_missing_skills": missing, "_pages": pages, "_used_ai": use_ai,
                    "_keywords": info["keywords"], "_analysis": info,
                    "_best_ats": best, "_blocked_keywords": blocked})

    with db.connect() as conn:
        cur = conn.execute(
            """INSERT INTO resumes(job_id, version, profile_version, playbook, template, content_json, pdf_path, ats_score,
                   missing_keywords, removed_items, cover_note, screening_answers, approved, created_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)""",
            (job_id, version, pv, playbook["name"], template, json.dumps(content, ensure_ascii=False), str(pdf_path),
             score, json.dumps(missing_kw), json.dumps(removed), cover, json.dumps(answers, ensure_ascii=False), db.now()),
        )
        resume_id = cur.lastrowid
    db.log_event("resume_generated", f"Resume v{version} ({template}, ATS {score}%{', AI' if use_ai else ', no AI'})",
                 job_id=job_id, data={"resume_id": resume_id, "removed": len(removed)})
    return get_resume(resume_id)


def update_resume(resume_id: int, edits: dict) -> dict:
    """Save the user's own edits from the dashboard and re-render the PDF."""
    r = get_resume(resume_id)
    content = r["content"]
    if "summary" in edits:
        content["summary"] = str(edits["summary"]).strip()
    if "skills" in edits:
        skills = edits["skills"]
        if isinstance(skills, str):
            skills = [s.strip() for s in skills.split(",")]
        content["skills"] = [s for s in skills if s]
    for key in ("experience", "projects"):
        for i, entry in enumerate(edits.get(key) or []):
            if i < len(content[key]) and "bullets" in entry:
                bullets = entry["bullets"]
                if isinstance(bullets, str):
                    bullets = bullets.splitlines()
                content[key][i]["bullets"] = [b.strip().lstrip("•-* ").strip() for b in bullets if b.strip()]
    if edits.get("template") in ("fresher", "experienced", "senior"):
        content["template"] = edits["template"]

    job = get_job(r["job_id"])
    vocab = build_vocabulary(load_profile(), list(load_playbooks().values()))
    # The user's edits are rendered exactly as written (max_pages=99 means: don't trim anything)
    to_render = {k: v for k, v in content.items() if not k.startswith("_")}
    to_render["max_pages"] = 99
    _, pages = render_pdf(to_render, Path(r["pdf_path"]))
    content["_pages"] = pages
    score, missing_kw = ats_score(content, content.get("_keywords") or [], vocab)
    cover = str(edits.get("cover_note", r["cover_note"]))
    answers = edits.get("screening_answers", r["screening_answers"])
    with db.connect() as conn:
        conn.execute("""UPDATE resumes SET content_json=?, template=?, ats_score=?, missing_keywords=?, cover_note=?,
                        screening_answers=?, approved=0 WHERE id=?""",
                     (json.dumps(content, ensure_ascii=False), content["template"], score, json.dumps(missing_kw),
                      cover, json.dumps(answers, ensure_ascii=False), resume_id))
    db.log_event("resume_edited", f"Resume v{r['version']} edited", job_id=job["id"])
    return get_resume(resume_id)


def approve_resume(resume_id: int) -> dict:
    r = get_resume(resume_id)
    with db.connect() as conn:
        conn.execute("UPDATE resumes SET approved = 1 WHERE id = ?", (resume_id,))
    if get_job(r["job_id"])["stage"] == "new":
        set_stage(r["job_id"], "ready")
    db.log_event("resume_approved", f"Resume v{r['version']} approved", job_id=r["job_id"])
    return get_resume(resume_id)
