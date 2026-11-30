"""Fetch jobs from public job APIs and feeds that allow it (no login, no scraping).

Company hiring platforms: Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee (company "slugs" in Settings).
Remote job boards: Remotive, Remote OK, We Work Remotely, Jobicy, Himalayas, Arbeitnow (switched on in Settings).

Each fetcher returns a list of plain dicts with the same keys:
    source, source_job_id, company, title, location, url, apply_url, description, posted_at
and optionally: remote_flag (the site says it is remote), extra_countries, via (board name to credit)
"""
import html
import logging
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

import httpx

log = logging.getLogger(__name__)
TIMEOUT = 30
HEADERS = {"User-Agent": "JobBot/0.1 (personal job search assistant)"}


class _TextExtractor(HTMLParser):
    """Very small HTML -> text converter that keeps paragraphs and bullet points."""
    BLOCK = {"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "tr", "section"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            self.parts.append("\n• ")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.BLOCK or tag == "li":
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def html_to_text(raw: str) -> str:
    if not raw:
        return ""
    raw = html.unescape(raw) if "&lt;" in raw else raw   # Greenhouse sends escaped HTML
    parser = _TextExtractor()
    parser.feed(raw)
    text = "".join(parser.parts).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    out, blank = [], False
    for ln in lines:
        if ln in ("", "•"):
            if not blank and out:
                out.append("")
            blank = True
        else:
            out.append(ln)
            blank = False
    return "\n".join(out).strip()


def _get(url: str):
    resp = httpx.get(url, headers=HEADERS, timeout=TIMEOUT, follow_redirects=True)
    if resp.status_code == 404:
        raise LookupError("company not found (check the slug)")
    resp.raise_for_status()
    return resp.json()


def _company_from_slug(slug: str) -> str:
    return re.sub(r"[-_]+", " ", slug).title()


def fetch_greenhouse(slug: str, prefilter=None) -> list[dict]:
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
    jobs = []
    for j in data.get("jobs", []):
        job_id = str(j.get("id"))
        jobs.append({
            "source": "greenhouse",
            "source_job_id": job_id,
            "company": j.get("company_name") or _company_from_slug(slug),
            "title": (j.get("title") or "").strip(),
            "location": ((j.get("location") or {}).get("name") or "").strip(),
            "url": j.get("absolute_url") or "",
            # Greenhouse's embeddable form. Works even when the company's posting page is on its own site
            # (the normal job page then redirects away from Greenhouse).
            "apply_url": f"https://boards.greenhouse.io/embed/job_app?for={slug}&token={job_id}",
            "description": html_to_text(j.get("content") or ""),
            "posted_at": (j.get("first_published") or j.get("updated_at") or "")[:10] or None,
        })
    return jobs


def fetch_lever(slug: str, prefilter=None) -> list[dict]:
    data = _get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if not isinstance(data, list):
        raise LookupError("unexpected reply from Lever")
    jobs = []
    for j in data:
        parts = [j.get("descriptionPlain") or html_to_text(j.get("description") or "")]
        for section in j.get("lists") or []:
            parts.append(f"{section.get('text', '')}:\n{html_to_text(section.get('content') or '')}")
        parts.append(j.get("additionalPlain") or "")
        created = j.get("createdAt")
        posted = datetime.fromtimestamp(created / 1000, tz=timezone.utc).date().isoformat() if created else None
        cats = j.get("categories") or {}
        url = j.get("hostedUrl") or ""
        jobs.append({
            "source": "lever",
            "source_job_id": str(j.get("id")),
            "company": _company_from_slug(slug),
            "title": (j.get("text") or "").strip(),
            "location": (cats.get("location") or ", ".join(cats.get("allLocations") or []) or "").strip(),
            "url": url,
            "apply_url": j.get("applyUrl") or (url.rstrip("/") + "/apply" if url else ""),
            "description": "\n\n".join(p for p in parts if p).strip(),
            "posted_at": posted,
        })
    return jobs


def _ms_to_date(value) -> str | None:
    try:
        return datetime.fromtimestamp(int(value) / (1000 if int(value) > 10**11 else 1), tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


# ---------------- more company hiring platforms (public job-board APIs) ----------------
def fetch_ashby(slug: str, prefilter=None) -> list[dict]:
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    jobs = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        locs = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or [] if isinstance(s, dict)]
        country = ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or ""
        url = j.get("jobUrl") or ""
        jobs.append({
            "source": "ashby", "source_job_id": str(j.get("id")), "company": _company_from_slug(slug),
            "title": (j.get("title") or "").strip(), "location": "; ".join(l for l in locs if l),
            "url": url, "apply_url": j.get("applyUrl") or url,
            "description": j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml") or ""),
            "posted_at": (j.get("publishedAt") or "")[:10] or None,
            "remote_flag": bool(j.get("isRemote")) or j.get("workplaceType") == "Remote",
            "extra_countries": [c.strip() for c in re.split(r"[|,]", country) if c.strip()],
        })
    return jobs


def fetch_smartrecruiters(slug: str, prefilter=None) -> list[dict]:
    """The list has no descriptions, so details are fetched only for jobs that pass your title/location filters."""
    jobs, offset = [], 0
    while offset < 1000:                                # at most 1,000 newest postings per company
        data = _get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset={offset}")
        content = data.get("content") or []
        for j in content:
            loc = j.get("location") or {}
            job = {
                "source": "smartrecruiters", "source_job_id": str(j.get("id")),
                "company": (j.get("company") or {}).get("name") or _company_from_slug(slug),
                "title": (j.get("name") or "").strip(),
                "location": loc.get("fullLocation") or ", ".join(x for x in (loc.get("city"), loc.get("country")) if x),
                "url": f"https://jobs.smartrecruiters.com/{slug}/{j.get('id')}", "apply_url": "",
                "description": "", "posted_at": (j.get("releasedDate") or "")[:10] or None,
                "remote_flag": bool(loc.get("remote")), "extra_countries": [loc.get("country")] if loc.get("country") else [],
                "_detail": j.get("ref"),
            }
            if prefilter is None or prefilter(job):
                jobs.append(job)
        offset += 100
        if len(content) < 100:
            break

    def detail(job):
        try:
            d = _get(job.pop("_detail"))
            sections = (d.get("jobAd") or {}).get("sections") or {}
            job["description"] = "\n\n".join(html_to_text((sections.get(k) or {}).get("text") or "")
                                             for k in ("jobDescription", "qualifications", "additionalInformation", "companyDescription"))
            job["url"] = d.get("postingUrl") or job["url"]
            job["apply_url"] = d.get("applyUrl") or job["url"]
        except (LookupError, httpx.HTTPError, ValueError):
            job.pop("_detail", None)
        return job

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(detail, jobs[:150]))     # details for at most 150 matching jobs per company


def fetch_workable(slug: str, prefilter=None) -> list[dict]:
    data = _get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true")
    company = data.get("name") or _company_from_slug(slug)
    jobs = []
    for j in data.get("jobs", []):
        loc = ", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x)
        jobs.append({
            "source": "workable", "source_job_id": str(j.get("shortcode")), "company": company,
            "title": (j.get("title") or "").strip(), "location": loc, "url": j.get("url") or "",
            "apply_url": j.get("application_url") or j.get("url") or "",
            "description": html_to_text(j.get("description") or ""), "posted_at": j.get("published_on") or None,
            "remote_flag": str(j.get("telecommuting")).lower() == "true",
            "extra_countries": [l.get("countryCode") for l in j.get("locations") or [] if isinstance(l, dict) and l.get("countryCode")],
        })
    return jobs


def fetch_recruitee(slug: str, prefilter=None) -> list[dict]:
    data = _get(f"https://{slug}.recruitee.com/api/offers/")
    jobs = []
    for j in data.get("offers", []):
        desc = html_to_text((j.get("description") or "") + (j.get("requirements") or ""))
        jobs.append({
            "source": "recruitee", "source_job_id": str(j.get("id") or j.get("guid")),
            "company": j.get("company_name") or _company_from_slug(slug), "title": (j.get("title") or j.get("sharing_title") or "").strip(),
            "location": j.get("location") or "", "url": j.get("careers_url") or "", "apply_url": j.get("careers_url") or "",
            "description": desc, "posted_at": (j.get("published_at") or "")[:10] or None,
            "remote_flag": bool(j.get("remote")), "extra_countries": [j.get("country_code")] if j.get("country_code") else [],
        })
    return jobs


COMPANY_FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby,
                    "smartrecruiters": fetch_smartrecruiters, "workable": fetch_workable, "recruitee": fetch_recruitee}


# ---------------- remote job boards (public APIs / feeds) ----------------
# Their terms ask for credit + a link back to the board's own page, and not too many requests
# (Remotive: max ~4 a day). JobBot shows "via <board>", links to the board's job page, and
# fetches each board at most every 6 hours (see jobs.fetch_new_jobs).
BOARD_NAMES = {"remotive": "Remotive", "remoteok": "Remote OK", "weworkremotely": "We Work Remotely",
               "jobicy": "Jobicy", "himalayas": "Himalayas", "arbeitnow": "Arbeitnow"}
SOFTWARE_HINT = re.compile(r"engineer|developer|programm|software|devops|sre\b|data|machine learning|\bml\b|\bai\b|"
                           r"qa\b|test|security|cloud|frontend|front-end|backend|back-end|full[- ]?stack|mobile|ios|android|"
                           r"architect|admin|analyst|scientist|designer|product", re.I)


def board_job(board: str, job_id, company, title, location, url, description, posted, remote=True, countries=None) -> dict:
    return {"source": board, "source_job_id": str(job_id), "company": (company or "").strip() or "Unknown",
            "title": html.unescape((title or "").strip()), "location": (location or "Remote").strip(), "url": url or "",
            "apply_url": url or "", "description": description, "posted_at": posted, "remote_flag": remote,
            "extra_countries": countries or [], "via": BOARD_NAMES[board]}


def fetch_remotive() -> list[dict]:
    data = _get("https://remotive.com/api/remote-jobs?category=software-dev")
    data2 = _get("https://remotive.com/api/remote-jobs?category=devops")
    return [board_job("remotive", j.get("id"), j.get("company_name"), j.get("title"), j.get("candidate_required_location"),
                      j.get("url"), html_to_text(j.get("description") or ""), (j.get("publication_date") or "")[:10] or None)
            for j in (data.get("jobs") or []) + (data2.get("jobs") or [])]


def fetch_remoteok() -> list[dict]:
    data = _get("https://remoteok.com/api")
    return [board_job("remoteok", j.get("id"), j.get("company"), j.get("position"), j.get("location") or "Remote",
                      j.get("url"), html_to_text(j.get("description") or ""), (j.get("date") or "")[:10] or None)
            for j in data if isinstance(j, dict) and j.get("position") and SOFTWARE_HINT.search(j.get("position", ""))]


def fetch_weworkremotely() -> list[dict]:
    jobs = []
    for cat in ("remote-programming-jobs", "remote-full-stack-programming-jobs", "remote-back-end-programming-jobs",
                "remote-front-end-programming-jobs", "remote-devops-sysadmin-jobs"):
        resp = httpx.get(f"https://weworkremotely.com/categories/{cat}.rss", headers=HEADERS, timeout=TIMEOUT, follow_redirects=True)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        for it in root.iter("item"):
            raw_title = (it.findtext("title") or "").strip()
            company, _, title = raw_title.partition(": ")
            link = it.findtext("link") or ""
            pub = it.findtext("pubDate") or ""
            try:
                posted = parsedate_to_datetime(pub).date().isoformat()
            except (TypeError, ValueError):
                posted = None
            jobs.append(board_job("weworkremotely", link or raw_title, company if title else "", title or raw_title,
                                  it.findtext("region") or "Remote", link, html_to_text(it.findtext("description") or ""), posted))
    return jobs


def fetch_jobicy() -> list[dict]:
    data = _get("https://jobicy.com/api/jobs?count=100")
    return [board_job("jobicy", j.get("id"), j.get("companyName"), j.get("jobTitle"), j.get("jobGeo") or "Remote",
                      j.get("url"), html_to_text(j.get("jobDescription") or j.get("jobExcerpt") or ""), (j.get("pubDate") or "")[:10] or None)
            for j in data.get("jobs") or [] if SOFTWARE_HINT.search(j.get("jobTitle") or "")]


def fetch_himalayas() -> list[dict]:
    jobs, cursor = [], None
    for _ in range(3):                                   # up to ~300 newest jobs
        data = _get("https://himalayas.app/jobs/api?limit=100" + (f"&cursor={cursor}" if cursor else ""))
        for j in data.get("jobs") or []:
            if not SOFTWARE_HINT.search(j.get("title") or ""):
                continue
            where = ", ".join(j.get("locationRestrictions") or []) or "Anywhere"
            jobs.append(board_job("himalayas", j.get("guid"), j.get("companyName"), j.get("title"), f"Remote ({where})",
                                  j.get("applicationLink") or j.get("guid"), html_to_text(j.get("description") or ""),
                                  _ms_to_date(j.get("pubDate")), countries=j.get("locationRestrictions") or []))
        cursor = data.get("nextCursor")
        if not cursor:
            break
    return jobs


def fetch_arbeitnow() -> list[dict]:
    jobs = []
    for page in (1, 2, 3):
        data = _get(f"https://www.arbeitnow.com/api/job-board-api?page={page}")
        for j in data.get("data") or []:
            if not SOFTWARE_HINT.search(j.get("title") or ""):
                continue
            jobs.append(board_job("arbeitnow", j.get("slug"), j.get("company_name"), j.get("title"),
                                  ("Remote, " if j.get("remote") else "") + (j.get("location") or "Germany"), j.get("url"),
                                  html_to_text(j.get("description") or ""), _ms_to_date(j.get("created_at")),
                                  remote=bool(j.get("remote"))))
        if not (data.get("links") or {}).get("next"):
            break
    return jobs


BOARD_FETCHERS = {"remotive": fetch_remotive, "remoteok": fetch_remoteok, "weworkremotely": fetch_weworkremotely,
                  "jobicy": fetch_jobicy, "himalayas": fetch_himalayas, "arbeitnow": fetch_arbeitnow}
FETCHERS = COMPANY_FETCHERS                     # (old name, kept for code that imports it)


def fetch_all(sources: dict, boards: list[str] | None = None, prefilter=None,
              workers: int = 12) -> tuple[list[dict], list[str], dict]:
    """Fetch every configured company and board AT THE SAME TIME (12 in parallel).
    Bad slugs / unreachable boards are skipped with a warning (never a crash).
    Returns (jobs, warnings, {source name: number of jobs})."""
    tasks = []
    for platform, fetch in COMPANY_FETCHERS.items():
        for slug in sources.get(platform) or []:
            slug = str(slug).strip()
            if slug:
                tasks.append((f"{platform}/{slug}", lambda f=fetch, s=slug: f(s, prefilter)))
    for board in boards or []:
        if board in BOARD_FETCHERS:
            tasks.append((BOARD_NAMES[board], BOARD_FETCHERS[board]))

    def run(task):
        name, fn = task
        try:
            found = fn()
            log.info("%s: %d jobs", name, len(found))
            return name, found, None
        except (LookupError, httpx.HTTPError, ValueError, ET.ParseError) as e:
            return name, [], f"Skipped {name}: {e}"

    jobs, warnings, counts = [], [], {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for name, found, warning in pool.map(run, tasks):
            counts[name] = len(found)
            jobs.extend(found)
            if warning:
                log.warning(warning)
                warnings.append(warning)
    return jobs, warnings, counts
