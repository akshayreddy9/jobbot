"""Captcha detection: JobBot must notice a captcha (so it can ask the person to solve it and wait),
and must NOT be fooled by the invisible reCAPTCHA many forms load on every page."""
import pytest

from jobbot.apply import fields as F

RECAPTCHA = "https://www.google.com/recaptcha/api2"


@pytest.fixture(scope="module")
def page():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:                      # Chromium not installed
            pytest.skip(f"Chromium not available: {e}")
        pg = browser.new_page()
        pg.route("**/*", lambda route: route.abort())   # never load the real captcha scripts (offline test)
        yield pg
        browser.close()


def check(page, html: str) -> dict:
    page.set_content(f"<html><body><form><input name='first_name'></form>{html}</body></html>")
    return page.evaluate(F.CAPTCHA_JS)


def test_plain_form_has_no_captcha(page):
    assert check(page, "") == {"challenge": False, "checkbox": False}


def test_invisible_recaptcha_is_ignored(page):
    html = f"<iframe src='{RECAPTCHA}/anchor?k=x&size=invisible' style='width:256px;height:60px'></iframe>"
    assert check(page, html) == {"challenge": False, "checkbox": False}


def test_visible_recaptcha_puzzle_is_a_challenge(page):
    html = (f"<div><iframe title='recaptcha challenge expires in two minutes' src='{RECAPTCHA}/bframe?k=x' "
            "style='width:400px;height:580px'></iframe></div>")
    assert check(page, html)["challenge"] is True


def test_hidden_recaptcha_puzzle_is_not_a_challenge(page):
    # Google keeps the puzzle frame on the page, hidden, after it has been solved
    html = (f"<div style='visibility:hidden'><iframe title='recaptcha challenge expires in two minutes' "
            f"src='{RECAPTCHA}/bframe?k=x' style='width:400px;height:580px'></iframe></div>")
    assert check(page, html)["challenge"] is False


def test_im_not_a_robot_checkbox(page):
    html = f"<iframe title='reCAPTCHA' src='{RECAPTCHA}/anchor?k=x&size=normal' style='width:304px;height:78px'></iframe>"
    assert check(page, html) == {"challenge": False, "checkbox": True}


def test_hcaptcha_and_cloudflare(page):
    assert check(page, "<iframe src='https://newassets.hcaptcha.com/captcha/v1/x/static/hcaptcha.html#frame=challenge' "
                       "style='width:400px;height:600px'></iframe>")["challenge"] is True
    assert check(page, "<iframe title='Widget containing a Cloudflare security challenge' "
                       "src='https://challenges.cloudflare.com/cdn-cgi/x' style='width:300px;height:65px'></iframe>")["challenge"]


def test_verify_you_are_human_text(page):
    assert check(page, "<h2>Please verify you are human</h2>")["challenge"] is True
