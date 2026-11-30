"""Raising the ATS score to the 90% target with TRUE keywords only (hard rule 1)."""
from jobbot.jd import analyse
from jobbot.playbooks import get_playbook
from jobbot.resume import tailor
from jobbot.resume.builder import best_possible_ats, boost_keywords
from jobbot.resume.render import _shrink_keeping_keywords, ats_score
from jobbot.skills import build_vocabulary

PROFILE = {
    "name": "Test Person", "headline": "Backend Engineer", "total_experience_years": 3,
    "skills": {"languages": ["Python", "SQL"], "tools": ["Docker"]},
    "experience": [{"company": "Real Co", "title": "Engineer", "start": "2022-01", "end": "present", "bullets": [
        "Built REST APIs in Python serving 2M requests a day",
        "Wrote SQL reports for the finance team",
        "Mentored two junior developers",
        "Set up Redis caching that cut page load time by 40%",      # the only place Redis appears
    ]}],
    "projects": [], "education": [], "certifications": [],
}
JD = "Backend Engineer at Acme. Requirements: Python, Redis, Docker, Kubernetes. Acme Acme Acme builds payments."


def _setup():
    vocab = build_vocabulary(PROFILE, [get_playbook("software-engineer")])
    info = analyse("Backend Engineer", JD, vocab, "Acme")
    content = tailor.tailor_local(PROFILE, get_playbook("software-engineer"), "experienced", 1, info, vocab)
    return vocab, info, content


def test_company_name_is_not_a_keyword():
    _vocab, info, _ = _setup()
    assert "acme" not in [k.lower() for k in info["keywords"]]


def test_boost_adds_true_keywords_and_never_false_ones():
    vocab, info, content = _setup()
    content["experience"][0]["bullets"] = content["experience"][0]["bullets"][:1]   # Redis bullet not shown
    content["skills"] = ["SQL"]                                                    # Docker/Python not listed
    content["summary"] = ""                                                        # (the summary mentions Docker)
    boost_keywords(content, PROFILE, info, vocab)
    text = " ".join(content["skills"] + content["experience"][0]["bullets"])
    assert "Redis" in text and "Docker" in content["skills"]       # true: from the profile
    assert "Kubernetes" not in text                                # not in the profile: never added
    real = set(PROFILE["experience"][0]["bullets"])
    assert set(content["experience"][0]["bullets"]) <= real        # only original bullets, no new text


def test_best_possible_names_what_blocks_the_target():
    vocab, info, _ = _setup()
    best, blocked = best_possible_ats(PROFILE, info, vocab)
    assert "Kubernetes" in blocked and best < 100


def test_trimming_keeps_lines_with_keywords():
    vocab, info, content = _setup()
    content["experience"][0]["bullets"] = list(PROFILE["experience"][0]["bullets"])
    before, _ = ats_score(content, info["keywords"], vocab)
    while _shrink_keeping_keywords(content, info["keywords"], vocab):
        pass
    after, _ = ats_score(content, info["keywords"], vocab)
    assert after == before                                          # cutting lines never lowered the score
    assert any("Redis" in b for b in content["experience"][0]["bullets"])


def test_sentence_end_period_is_not_part_of_a_keyword():
    vocab = build_vocabulary(PROFILE, [get_playbook("software-engineer")])
    info = analyse("Engineer", "We improve the release process. The release process matters.", vocab)
    assert "process." not in info["keywords"] and "process" in info["keywords"]
