"""Resume content -> HTML (Jinja2) -> PDF (Playwright Chromium), plus the ATS match score."""
import copy
import logging
from io import BytesIO
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from pypdf import PdfReader

from ..skills import Vocabulary, norm

log = logging.getLogger(__name__)
TEMPLATE_DIR = Path(__file__).parent / "templates"
TEMPLATES = ("fresher", "experienced", "senior")

_env = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=select_autoescape(["html"]))


class RenderError(Exception):
    """PDF could not be made; message is safe to show."""


def render_html(content: dict, font_size: float = 10.0) -> str:
    template = content.get("template") if content.get("template") in TEMPLATES else "experienced"
    return _env.get_template(f"{template}.html").render(c=content, font_size=font_size)


def html_to_pdf_bytes(html: str) -> bytes:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise RenderError("Playwright is not installed. Run the install script again.") from e
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                page.set_content(html, wait_until="load")
                return page.pdf(format="A4", print_background=True, prefer_css_page_size=True)
            finally:
                browser.close()
    except PlaywrightError as e:
        if "Executable doesn't exist" in str(e) or "playwright install" in str(e):
            raise RenderError("The PDF browser is missing. Run: .venv\\Scripts\\python -m playwright install chromium "
                              "(Mac: .venv/bin/python -m playwright install chromium)") from e
        raise RenderError(f"Could not create the PDF: {str(e).splitlines()[0]}") from e


def page_count(pdf: bytes) -> int:
    return len(PdfReader(BytesIO(pdf)).pages)


def _shrink(content: dict) -> bool:
    """Make the resume a bit shorter, least important things first.
    Returns False when there is nothing sensible left to cut."""
    recent, older = (content["experience"][:1], content["experience"][1:])
    if any(len(e["bullets"]) > 2 for e in older):          # 1) older jobs: max 2 bullets
        for e in older:
            e["bullets"] = e["bullets"][:2]
        return True
    if len(content["projects"]) > 1:                        # 2) keep only the best project
        content["projects"] = content["projects"][:1]
        return True
    if recent and len(recent[0]["bullets"]) > 4:            # 3) latest job: max 4 bullets
        recent[0]["bullets"] = recent[0]["bullets"][:4]
        return True
    if any(len(e["bullets"]) > 1 for e in older):           # 4) older jobs: 1 bullet
        for e in older:
            e["bullets"] = e["bullets"][:1]
        return True
    if len(content["skills"]) > 16:                         # 5) fewer skills
        content["skills"] = content["skills"][:16]
        return True
    return False


def _shrink_keeping_keywords(content: dict, keywords: list[str], vocab: Vocabulary) -> bool:
    """Cut ONE line whose job keywords also appear elsewhere on the resume, so the ATS score doesn't drop.
    Least important first: project bullets, older-job bullets, then the latest job's extra bullets.
    Returns False when every remaining line carries a keyword nothing else has."""
    missing_now = set(keywords_not_in(resume_text(content), keywords, vocab))
    spots = []                                              # (list, index), in the order we prefer to cut
    for p in reversed(content["projects"]):
        spots += [(p["bullets"], i) for i in reversed(range(len(p["bullets"])))]
    for e in reversed(content["experience"][1:]):
        spots += [(e["bullets"], i) for i in reversed(range(1, len(e["bullets"])))]   # keep 1 per older job
    if content["experience"]:
        b = content["experience"][0]["bullets"]
        spots += [(b, i) for i in reversed(range(2, len(b)))]                         # keep 2 for the latest job
    for lst, i in spots:
        removed = lst.pop(i)
        if set(keywords_not_in(resume_text(content), keywords, vocab)) == missing_now:
            return True                                     # nothing lost: keep the cut
        lst.insert(i, removed)                              # this line had a keyword: put it back
    return False


def render_pdf(content: dict, out_path: Path, keywords: list[str] | None = None,
               vocab: Vocabulary | None = None) -> tuple[dict, int]:
    """Render to PDF, trimming lower-priority lines until it fits max_pages.
    With keywords + vocab, lines holding job keywords are cut last (protects the ATS score).
    Returns (the content actually rendered, number of pages)."""
    content = copy.deepcopy(content)
    max_pages = int(content.get("max_pages") or 2)
    font = 10.0
    pdf = html_to_pdf_bytes(render_html(content, font))
    pages = page_count(pdf)
    attempts = 0
    while pages > max_pages and attempts < 20:
        cut = bool(keywords and vocab) and _shrink_keeping_keywords(content, keywords, vocab)
        if not cut and not _shrink(content):   # nothing left to cut: use a slightly smaller font
            if font <= 9.0:
                break
            font -= 0.5
        attempts += 1
        pdf = html_to_pdf_bytes(render_html(content, font))
        pages = page_count(pdf)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        out_path.write_bytes(pdf)
    except PermissionError as e:
        raise RenderError(f"Can't overwrite {out_path.name}. Close it if it is open in a PDF viewer, then try again.") from e
    return content, pages


def resume_text(content: dict) -> str:
    """Plain text of the resume (what an ATS 'sees')."""
    parts = [(content.get("header") or {}).get("headline", ""), content.get("summary", ""),
             ", ".join(content.get("skills", []))]
    for e in content.get("experience", []):
        parts += [e["title"], e["company"], *e["bullets"]]
    for p in content.get("projects", []):
        parts += [p["name"], p.get("description", ""), ", ".join(p.get("tools", [])), *p["bullets"]]
    for ed in content.get("education", []):
        parts.append(ed["degree"])
    parts += content.get("certifications", [])
    return "\n".join(parts)


def keywords_not_in(text: str, keywords: list[str], vocab: Vocabulary) -> list[str]:
    """The keywords (as given) that don't appear in the text, as a skill or as a plain word."""
    found_skills = set(vocab.find(text))
    low = text.lower()
    return [k for k in keywords if norm(k) not in found_skills and k.lower() not in low]


def ats_score(content: dict, keywords: list[str], vocab: Vocabulary) -> tuple[int, list[str]]:
    """Keyword coverage % of the final resume vs. the job's top keywords."""
    if not keywords:
        return 100, []
    missing = keywords_not_in(resume_text(content), keywords, vocab)
    score = round(100 * (len(keywords) - len(missing)) / len(keywords))
    return score, [vocab.name(k) for k in missing]
