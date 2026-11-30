"""Reading emailed security codes (optional feature)."""
from email.message import EmailMessage

from fastapi.testclient import TestClient

from jobbot.apply import email_code as E


def test_finds_the_code_in_typical_emails():
    greenhouse = ("Security code for your application to GitLab. Hi AKSHAY, Copy and paste this code into the "
                  "security code field on your application: Xk7pQ2mZ This code expires in 10 minutes.")
    assert E.find_code(greenhouse) == "Xk7pQ2mZ"
    assert E.find_code("Your verification code is 482913. It is valid for 5 minutes.") == "482913"
    assert E.find_code("Your one-time code: ABCDEFGH") == "ABCDEFGH"


def test_ignores_emails_without_a_code():
    assert E.find_code("Thank you for applying to GitLab! We will review your application.") is None
    assert E.find_code("Use promo code below to save 20%") is None      # not a security-code email


def test_reads_html_emails():
    msg = EmailMessage()
    msg["Subject"] = "Your security code"
    msg.set_content("plain part")
    msg.add_alternative("<html><body><p>Enter this code: <b>Ab12Cd34</b></p></body></html>", subtype="html")
    assert E.find_code(E._text_of(msg)) == "Ab12Cd34"


def test_email_settings_never_send_the_password_back(monkeypatch, tmp_path):
    from jobbot import paths
    from jobbot.server import create_app
    saved = {}
    monkeypatch.setattr("jobbot.server.load_config", lambda: {"ai": {"provider": "demo"}, **saved})
    monkeypatch.setattr("jobbot.server.save_config", lambda cfg: saved.update(cfg))
    client = TestClient(create_app(), base_url="http://localhost")   # the safety guard only allows localhost
    h = {"X-JobBot": "1"}
    r = client.post("/api/settings/email", headers=h, json={"enabled": True, "address": "me@example.com",
                                                             "app_password": "abcd efgh ijkl mnop"})
    assert r.status_code == 200 and saved["email_code"]["app_password"] == "abcd efgh ijkl mnop"
    got = client.get("/api/settings/email").json()
    assert got["password_set"] is True and "abcd" not in str(got)
    # Saving again with an empty password box keeps the saved one
    client.post("/api/settings/email", headers=h, json={"enabled": True, "address": "me@example.com"})
    assert saved["email_code"]["app_password"] == "abcd efgh ijkl mnop"
    # Turning it on without a password is refused
    saved.clear()
    r = client.post("/api/settings/email", headers=h, json={"enabled": True, "address": "me@example.com"})
    assert r.status_code >= 400


def test_code_from_email_is_handed_to_the_apply_flow(monkeypatch):
    from jobbot.apply.runner import ApplySession
    monkeypatch.setattr("jobbot.apply.runner.load_config", lambda: {"email_code": {}})
    s = ApplySession(0, {"company": "X", "id": 0}, {}, "https://example.com")
    seen = {}

    def fake_wait(cfg, since, skip, should_stop, timeout=150):
        seen["skip"] = set(skip)
        return "Xk7pQ2mZ"
    monkeypatch.setattr(E, "wait_for_code", fake_wait)
    s._tried_codes = {"OLDCODE1"}
    s._read_code_from_email()
    assert s._code == "Xk7pQ2mZ" and seen["skip"] == {"OLDCODE1"}

    # A login problem becomes a message for the user, not a crash
    def broken(*a, **k):
        raise E.EmailCodeError("Email login failed.")
    monkeypatch.setattr(E, "wait_for_code", broken)
    s._code = None
    s._read_code_from_email()
    assert s._code is None and "Email login failed" in s._email_problem
