"""Upload a PDF/DOCX resume -> the AI DRAFTS profile.yaml -> the user reviews it and saves.

Nothing is saved automatically. The draft is shown in the Profile editor for checking.
"""
import io
import json
import logging
import re

import yaml

from . import ai, paths
from .ai.json_utils import generate_json
from .skills import build_vocabulary

log = logging.getLogger(__name__)

PROFILE_KEYS = ["name", "email", "phone", "city", "links", "headline", "total_experience_years", "notice_period",
                "current_ctc", "expected_ctc", "work_authorization", "education", "experience", "projects", "skills",
                "certifications", "languages_spoken", "preferred_roles", "preferred_cities", "minimum_salary",
                "deal_breakers", "standard_answers"]


def extract_text(filename: str, data: bytes) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    elif name.endswith(".docx"):
        import docx
        d = docx.Document(io.BytesIO(data))
        text = "\n".join(p.text for p in d.paragraphs)
    elif name.endswith((".txt", ".md")):
        text = data.decode("utf-8", errors="replace")
    else:
        raise ValueError("Please upload a PDF, DOCX or TXT file.")
    text = text.strip()
    if len(text) < 100:
        raise ValueError("Couldn't read text from this file (is it a scanned image?). Try a DOCX or a text-based PDF.")
    return text


PROMPT = """Below is a resume. Copy its facts into JSON with exactly these keys:
name, email, phone, city, links {{linkedin, github, portfolio}}, headline, total_experience_years (number),
education [{{degree, institution, start, end, grade}}],
experience [{{company, title, location, start (YYYY-MM), end (YYYY-MM or "present"), bullets [..]}}],
projects [{{name, link, description, tools [..], bullets [..]}}],
skills {{group_name: [..]}}, certifications [{{name, year}}], languages_spoken [..], preferred_roles [..]
RULES: copy facts exactly as written - do not invent or improve anything. Use "" or [] when something is not in the resume.
Keep every number in the bullets exactly as written.

RESUME:
{text}"""


def draft_with_ai(text: str) -> dict:
    provider = ai.get_provider()
    if provider.name == "demo":
        return draft_locally(text)
    return generate_json(provider, PROMPT.format(text=text[:12000]),
                         system="You convert resumes to JSON. You never invent facts.")


def draft_locally(text: str) -> dict:
    """Very simple no-AI draft: contact details + skills we recognise. The rest is left for the user."""
    email = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)
    phone = re.search(r"\+?\d[\d \-()]{8,}\d", text)
    linkedin = re.search(r"(https?://)?(www\.)?linkedin\.com/in/[\w\-]+", text)
    github = re.search(r"(https?://)?(www\.)?github\.com/[\w\-]+", text)
    first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    vocab = build_vocabulary()
    skills = [vocab.name(s) for s in vocab.find(text)]
    return {
        "name": first_line[:60], "email": email.group(0) if email else "", "phone": phone.group(0) if phone else "",
        "links": {"linkedin": linkedin.group(0) if linkedin else "", "github": github.group(0) if github else "", "portfolio": ""},
        "skills": {"from_resume": skills},
    }


def to_profile_yaml(draft: dict) -> str:
    """Merge the draft into the profile template structure and return YAML text for review."""
    template = yaml.safe_load(paths.ROOT.joinpath("profile.example.yaml").read_text(encoding="utf-8"))
    blank = {k: ("" if isinstance(v, (str, int, float)) else type(v)()) for k, v in template.items()}
    blank["links"] = {"linkedin": "", "github": "", "portfolio": ""}
    blank["standard_answers"] = {k: "" for k in template.get("standard_answers", {})}
    out = {k: blank.get(k, "") for k in PROFILE_KEYS}
    for k, v in (draft or {}).items():
        if k in out and v not in (None, "", [], {}):
            out[k] = v
    header = ("# DRAFT made from your uploaded resume. CHECK EVERY LINE, fix mistakes, fill the gaps\n"
              "# (notice period, preferred roles/cities, standard answers), then click Save profile.\n")
    return header + yaml.safe_dump(out, sort_keys=False, allow_unicode=True, width=110)


def draft_profile(filename: str, data: bytes) -> str:
    text = extract_text(filename, data)
    draft = draft_with_ai(text)          # AI errors are shown to the user as friendly messages
    if not isinstance(draft, dict):
        raise ai.AIError("The AI didn't return a usable profile. Try again or fill the profile by hand.")
    log.info("profile draft keys: %s", json.dumps(sorted(draft)))
    return to_profile_yaml(draft)
