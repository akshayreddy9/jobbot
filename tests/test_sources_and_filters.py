"""Remote / country detection, role categories, new job sources (with fake HTTP replies) and job-list filters."""
import json

import pytest

from jobbot import company_directory, db, fetchers, jobs
from jobbot.location import canonical_country, detect, open_to_country
from jobbot.playbooks import classify_title, load_playbooks
from jobbot.profile import load_profile

PROFILE = {"name": "A", "email": "a@b.c", "skills": {"x": ["Python"]}, "preferred_roles": ["Software Engineer"],
           "preferred_cities": ["Hyderabad", "India"]}


# ---------------- location ----------------
@pytest.mark.parametrize("loc, remote, countries, worldwide", [
    ("Bengaluru, India", False, ["India"], False),
    ("Remote - US", True, ["United States"], False),
    ("Anywhere in the World", True, [], True),
    ("Hybrid (Berlin)", False, ["Germany"], False),
    ("San Francisco, CA", False, ["United States"], False),
    ("Chennai, in", False, ["India"], False),          # SmartRecruiters writes country codes in lower case
    ("London, UK", False, ["United Kingdom"], False),
    ("Remote", True, [], True),
])
def test_detect(loc, remote, countries, worldwide):
    d = detect(loc)
    assert (d["remote"], d["countries"], d["worldwide"]) == (remote, countries, worldwide)


def test_remote_limited_in_description():
    d = detect("Remote", description="You must be based in the United States to apply.")
    assert d["countries"] == ["United States"] and not d["worldwide"]
    assert not open_to_country(d, "India")


def test_open_to_country():
    assert open_to_country(detect("Remote - APAC"), "India")
    assert not open_to_country(detect("Remote - EMEA"), "India")
    assert open_to_country(detect("Remote - EMEA"), "Germany")
    assert open_to_country(detect("Pune, India"), "India")
    assert canonical_country("in") == "India" and canonical_country("usa") == "United States"
    assert canonical_country("Atlantis") is None


# ---------------- role categories ----------------
@pytest.mark.parametrize("title, category", [
    ("Senior Frontend Engineer", "frontend-developer"), ("Android Developer", "mobile-developer"),
    ("Site Reliability Engineer", "devops-cloud"), ("Data Engineer", "data-engineer"),
    ("Machine Learning Engineer", "ml-ai-engineer"), ("Data Scientist", "data-scientist"),
    ("SDET", "qa-test-engineer"), ("Application Security Engineer", "security-engineer"),
    ("Embedded Firmware Engineer", "embedded-engineer"), ("Salesforce Developer", "crm-platform-developer"),
    ("Backend Engineer, Payments", "software-engineer"), ("Studios Coordinator", None), ("Civil Engineer", None),
])
def test_classify_title(title, category):
    assert classify_title(title) == category


def test_every_playbook_is_complete():
    for name, pb in load_playbooks().items():
        for key in ("title", "title_keywords", "keyword_bank", "section_order", "summary_formula"):
            assert pb.get(key), f"{name} has no {key}"


# ---------------- filters ----------------
def job(title="Software Engineer", location="Hyderabad, India", **extra):
    return {"title": title, "location": location, "description": "", **extra}


def test_remote_modes_and_countries():
    include = {"filters": {"remote": "include"}}
    assert jobs.passes_filters(job(location="Remote"), include, PROFILE)[0]            # worldwide remote kept
    assert not jobs.passes_filters(job(location="Remote - US"), include, PROFILE)[0]   # India is a preferred place
    assert not jobs.passes_filters(job(location="Berlin, Germany"), include, PROFILE)[0]
    assert jobs.passes_filters(job(location="Pune, India"), include, PROFILE)[0]       # same country counts
    only = {"filters": {"remote": "only"}}
    assert not jobs.passes_filters(job(), only, PROFILE)[0]
    assert jobs.passes_filters(job(location="Remote - APAC"), only, PROFILE)[0]
    exclude = {"filters": {"remote": "exclude"}}
    assert not jobs.passes_filters(job(location="Remote"), exclude, PROFILE)[0]
    germany = {"filters": {"remote": "include", "countries": ["Germany"], "locations": ["Berlin"]}}
    assert jobs.passes_filters(job(location="Remote - EMEA"), germany, PROFILE)[0]
    assert jobs.passes_filters(job(location="Munich, Germany"), germany, PROFILE)[0]


def test_categories_and_exclude_words():
    cfg = {"filters": {"categories": ["frontend-developer", "devops-cloud"], "remote": "include",
                       "exclude_words": ["intern"]}}
    assert jobs.passes_filters(job("React Developer"), cfg, PROFILE)[0]
    assert jobs.passes_filters(job("Platform Engineer"), cfg, PROFILE)[0]
    assert not jobs.passes_filters(job("Data Scientist"), cfg, PROFILE)[0]
    assert not jobs.passes_filters(job("Frontend Intern"), cfg, PROFILE)[0]
    assert not jobs.passes_filters(job("Frontend Internship"), cfg, PROFILE)[0]
    assert jobs.passes_filters(job("Frontend Engineer, Internal Tools"), cfg, PROFILE)[0]   # "Internal" isn't "intern"


# ---------------- sources (fake HTTP) ----------------
FAKE = {
    "https://api.ashbyhq.com/posting-api/job-board/acme": {"jobs": [
        {"id": "a1", "title": "Backend Engineer", "location": "Remote", "isRemote": True, "isListed": True,
         "publishedAt": "2026-11-20T10:00:00Z", "jobUrl": "https://jobs.ashbyhq.com/acme/a1",
         "applyUrl": "https://jobs.ashbyhq.com/acme/a1/application", "descriptionPlain": "Python, AWS",
         "address": {"postalAddress": {"addressCountry": "India"}}},
        {"id": "a2", "title": "Hidden", "isListed": False}]},
    "https://remotive.com/api/remote-jobs?category=software-dev": {"jobs": [
        {"id": 7, "title": "Go Developer", "company_name": "Gopher Inc", "candidate_required_location": "Worldwide",
         "url": "https://remotive.com/remote-jobs/software-dev/go-7", "description": "<p>Go</p>", "publication_date": "2026-11-25T00:00:00"}]},
    "https://remotive.com/api/remote-jobs?category=devops": {"jobs": []},
}


def fake_get(url):
    if url.startswith("https://api.smartrecruiters.com/v1/companies/Acme/postings?"):
        return {"content": [
            {"id": "s1", "name": "QA Engineer", "location": {"city": "Pune", "country": "in", "fullLocation": "Pune, India"},
             "releasedDate": "2026-11-28T00:00:00Z", "ref": "https://api.smartrecruiters.com/v1/companies/Acme/postings/s1"},
            {"id": "s2", "name": "Warehouse Associate", "location": {"city": "Pune", "country": "in"},
             "ref": "https://api.smartrecruiters.com/v1/companies/Acme/postings/s2"}]}
    if url.endswith("/postings/s1"):
        return {"postingUrl": "https://jobs.smartrecruiters.com/Acme/s1", "applyUrl": "https://jobs.smartrecruiters.com/Acme/s1/apply",
                "jobAd": {"sections": {"jobDescription": {"text": "<p>Selenium, Java</p>"}}}}
    if url.endswith("/postings/s2"):
        raise AssertionError("details must only be fetched for jobs that pass the filters")
    if url in FAKE:
        return FAKE[url]
    raise LookupError("company not found (check the slug)")


def test_fetchers_with_fake_http(monkeypatch):
    monkeypatch.setattr(fetchers, "_get", fake_get)
    found, warnings, counts = fetchers.fetch_all(
        {"ashby": ["acme"], "smartrecruiters": ["Acme"], "lever": ["nope"]}, ["remotive"],
        prefilter=lambda j: "engineer" in j["title"].lower())
    by_source = {j["source"]: j for j in found}
    a = by_source["ashby"]
    assert a["remote_flag"] and a["extra_countries"] == ["India"] and a["apply_url"].endswith("/application")
    assert "Hidden" not in [j["title"] for j in found]
    s = by_source["smartrecruiters"]
    assert s["description"].strip() == "Selenium, Java" and s["apply_url"].endswith("/apply")
    assert [j["title"] for j in found if j["source"] == "smartrecruiters"] == ["QA Engineer"]
    r = by_source["remotive"]
    assert r["via"] == "Remotive" and r["remote_flag"] and r["url"].startswith("https://remotive.com/")
    assert counts["lever/nope"] == 0 and any("lever/nope" in w for w in warnings)


# ---------------- saved jobs: filters, facets, backfill, directory ----------------
def test_list_filters_facets_and_backfill(sandbox):
    profile = load_profile()
    for title, loc in [("Frontend Engineer", "Remote"), ("DevOps Engineer", "Berlin, Germany"),
                       ("Backend Engineer", "Remote - US"), ("QA Engineer", "Pune, India")]:
        jobs.insert_job({"source": "manual", "company": "Acme", "title": title, "location": loc,
                         "description": "Python"}, profile)
    assert {j["title"] for j in jobs.list_jobs(remote="remote")} == {"Frontend Engineer", "Backend Engineer"}
    assert {j["title"] for j in jobs.list_jobs(country="India")} == {"Frontend Engineer", "QA Engineer"}   # + worldwide remote
    assert [j["title"] for j in jobs.list_jobs(category="devops-cloud")] == ["DevOps Engineer"]
    assert [j["title"] for j in jobs.list_jobs(q="qa")] == ["QA Engineer"]
    f = jobs.facets()
    assert f["remote"] == 2 and f["countries"]["Germany"] == 1 and f["categories"]["qa-test-engineer"] == 1

    with db.connect() as conn:                       # a job saved by an older JobBot version
        conn.execute("UPDATE jobs SET location_info = '{}', category = NULL, remote = 0 WHERE title = 'Frontend Engineer'")
    assert jobs.backfill_annotations() == 1
    j = [x for x in jobs.list_jobs() if x["title"] == "Frontend Engineer"][0]
    assert j["remote"] and j["worldwide"] and j["category"] == "frontend-developer"


def test_board_rate_limit_and_directory(sandbox):
    assert jobs._board_due("remotive")
    db.set_setting("board_last_fetch:remotive", db.now())
    assert not jobs._board_due("remotive")          # at most every 6 hours
    sources = {"greenhouse": ["stripe", "mycompany"]}
    added = company_directory.merge_into(sources)
    assert "mycompany" in sources["greenhouse"] and sources["greenhouse"].count("stripe") == 1
    assert added == company_directory.total() - 1 and "openai" in sources["ashby"]
    json.dumps(sources)
