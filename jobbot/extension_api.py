"""Backend for the JobBot Chrome extension (the folder `extension/`).

Why an extension: sites can tell when a browser window is controlled by automation, and many then reject the
application after the captcha ("an error occurred"). The extension fills the form inside the user's OWN normal
browser instead; the user solves any captcha and clicks Submit themselves. Nothing is submitted by JobBot.

The extension sends the form's fields (label text, type, options) and the page address; JobBot answers with
what to type, using exactly the same rules as the in-app Apply (apply/fields.py: profile facts, saved answers,
questions it can't answer are left for the user).
"""
import logging
import re
from pathlib import Path

from . import db, jobs
from .apply import fields as F
from .profile import load_profile
from .resume.builder import build_resume, latest_resume

log = logging.getLogger(__name__)
EXTENSION_VERSION = "1.0"


def _resume_for(job: dict | None, build: bool) -> dict | None:
    if not job:
        return None
    r = latest_resume(job["id"])
    if r and (r["approved"] or not build):
        return r
    return build_resume(job["id"]) if build else r


def plan_for_page(url: str, fields: list[dict], build_resume_if_missing: bool = True) -> dict:
    """What to type into each field of an application page open in the user's browser."""
    if not isinstance(fields, list) or len(fields) > 400:
        raise ValueError("No form fields were sent.")
    job = jobs.find_by_url(url)
    profile = load_profile()
    resume = _resume_for(job, build_resume_if_missing)
    cover_note = (resume or {}).get("cover_note") or ""
    cover_path = None
    if resume and resume.get("pdf_path"):
        cover_path = Path(resume["pdf_path"]).with_name(Path(resume["pdf_path"]).stem + "_cover.txt")
        cover_path.write_text(cover_note, encoding="utf-8")
    ctx = {
        "profile": profile, "company": (job or {}).get("company", ""),
        "resume_path": "FILE:resume" if resume else "", "cover_note": cover_note,
        "cover_path": "FILE:cover" if cover_path else "",
        "screening": (resume or {}).get("screening_answers") or {}, "saved": F.load_saved_answers(),
    }
    clean = []
    for f in fields:                      # only the keys plan() uses, with safe types
        if not isinstance(f, dict) or not f.get("id"):
            continue
        clean.append({
            "id": str(f["id"])[:40], "tag": str(f.get("tag", ""))[:20], "type": str(f.get("type", "text"))[:20],
            "name": str(f.get("name", ""))[:120], "elid": str(f.get("elid", ""))[:120],
            "label": str(f.get("label", ""))[:300], "option_label": str(f.get("option_label", ""))[:200],
            "required": bool(f.get("required")), "value": str(f.get("value", ""))[:50],
            "options": [str(o)[:150] for o in (f.get("options") or [])][:200],
        })
    fills, questions, by_id = F.plan(clean, ctx)
    out = []
    for f, value in fills:
        if f["type"] == "file" and (not value or not str(value).startswith("FILE:")):
            continue                      # no tailored resume for an unknown job: leave the upload to the user
        out.append({"id": f["id"], "type": f["type"], "value": value, "options": f.get("options") or [],
                    "option_ids": f.get("option_ids") or [], "single_checkbox": bool(f.get("single_checkbox")),
                    "label": f.get("label", "")})
    return {
        "job": {"id": job["id"], "title": job["title"], "company": job["company"], "stage": job["stage"]} if job else None,
        "resume": {"name": Path(resume["pdf_path"]).name, "ats": resume.get("ats_score")} if resume and resume.get("pdf_path") else None,
        "fills": out,
        "questions": [{"id": q["fid"], "label": q["label"], "required": q["required"]} for q in questions],
        "message": ("" if job else "This job isn't in JobBot yet, so your details are filled but no tailored resume is "
                    "attached. Add it in JobBot (Jobs → + Add job manually) to get one."),
    }


def file_for(job_id: int, kind: str) -> tuple[Path, str]:
    """(path, media type) of the tailored resume PDF or the cover note for a job."""
    r = latest_resume(job_id)
    if not r or not r.get("pdf_path"):
        raise LookupError("No resume for this job yet.")
    pdf = Path(r["pdf_path"])
    if kind == "cover":
        path = pdf.with_name(pdf.stem + "_cover.txt")
        if not path.exists():
            path.write_text(r.get("cover_note") or "", encoding="utf-8")
        return path, "text/plain"
    if not pdf.exists():
        raise LookupError("The resume PDF is missing. Open the job in JobBot and click Regenerate.")
    return pdf, "application/pdf"


def mark_applied(url: str, answers: dict | None = None, remember: bool = False) -> dict:
    """The user submitted the application in their own browser and clicked 'Mark as applied'."""
    job = jobs.find_by_url(url)
    if remember and answers:
        for label, value in list(answers.items())[:50]:
            label, value = str(label).strip(), str(value).strip()
            if label and value and len(value) < 500 and not re.search(r"password", label, re.I):
                F.save_answer(label, value)
    if not job:
        raise LookupError("This job isn't in JobBot, so it can't be marked. Add it with Jobs → + Add job manually.")
    resume = latest_resume(job["id"])
    now = db.now()
    with db.connect() as conn:
        cur = conn.execute("INSERT INTO applications(job_id, resume_id, method, status, applied_at, created_at, updated_at) "
                           "VALUES(?, ?, 'extension', 'marked_applied', ?, ?, ?)",
                           (job["id"], resume["id"] if resume else None, now, now, now))
        app_id = cur.lastrowid
    if job["stage"] not in ("applied", "interview", "offer"):
        jobs.set_stage(job["id"], "applied")
    db.log_event("applied", "Applied in your own browser (JobBot extension)", job_id=job["id"], application_id=app_id)
    return {"ok": True, "job": {"id": job["id"], "title": job["title"], "company": job["company"]}}
