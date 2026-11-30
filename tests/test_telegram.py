"""Telegram bot tests with a fake Telegram (nothing goes over the internet)."""
import pytest

from jobbot import apply_queue, jobs, telegram_bot
from jobbot.apply import runner
from jobbot.config import load_config, save_config
from jobbot.profile import load_profile

OWNER, STRANGER = "1001", "2002"


class FakeTelegram:
    """Records every call the bot makes; sendMessage calls are kept as (chat, text, buttons)."""

    def __init__(self):
        self.sent = []

    def __call__(self, method, data, files=None):
        if method == "sendMessage":
            kb = (data.get("reply_markup") or {}).get("inline_keyboard") or []
            self.sent.append((str(data["chat_id"]), data["text"], [b["callback_data"] for row in kb for b in row]))
        if method == "getMe":
            return {"username": "test_jobbot"}
        return {}

    def texts(self):
        return [t for _c, t, _b in self.sent]


@pytest.fixture
def bot(sandbox, monkeypatch):
    fake = FakeTelegram()
    b = telegram_bot.TelegramBot("123:abc", transport=fake)
    b.fake = fake
    # Run "background" sends right away so tests can check them
    monkeypatch.setattr(b, "send_async", lambda text, buttons=None: b.send(text, buttons))
    return b


def msg(chat, text):
    return {"update_id": 1, "message": {"chat": {"id": int(chat)}, "text": text}}


def pair(bot):
    bot.handle_update(msg(OWNER, f"/start {telegram_bot.pair_code()}"))


def test_pairing_needs_the_code_and_only_owner_is_obeyed(bot):
    bot.handle_update(msg(OWNER, "/start 000000"))
    assert "isn't right" in bot.fake.texts()[-1] and not bot.paired()
    code = telegram_bot.pair_code()
    pair(bot)
    assert bot.paired() and load_config()["telegram"]["chat_id"] == OWNER
    assert telegram_bot.pair_code() != code                          # the code works only once
    n = len(bot.fake.sent)
    bot.handle_update(msg(STRANGER, "/status"))                      # strangers are ignored completely
    bot.handle_update(msg(STRANGER, f"/start {telegram_bot.pair_code()}"))
    assert all(c != STRANGER or "private" in t for c, t, _ in bot.fake.sent[n:])
    assert load_config()["telegram"]["chat_id"] == OWNER


def test_commands(bot):
    pair(bot)
    for cmd in ("/help", "/status", "/today", "/queue", "/usage", "/events", "/activity", "/battery", "/outbox"):
        before = len(bot.fake.sent)
        bot.handle_update(msg(OWNER, cmd))
        assert len(bot.fake.sent) > before, cmd
    bot.handle_update(msg(OWNER, "/brief"))
    assert "job number" in bot.fake.texts()[-1]
    bot.handle_update(msg(OWNER, "/nonsense"))
    assert "/help" in bot.fake.texts()[-1]


def test_jobs_and_queue_buttons(bot):
    pair(bot)
    job_id = jobs.insert_job({"source": "manual", "company": "Acme", "title": "Backend Engineer", "location": "Pune",
                              "url": "https://jobs.lever.co/acme/1", "apply_url": "https://jobs.lever.co/acme/1",
                              "description": "Requirements:\n- Python\n- FastAPI\n- PostgreSQL\n- Docker\n- Redis"},
                             load_profile())
    bot.handle_update(msg(OWNER, "/jobs"))
    buttons = [b for _c, _t, bs in bot.fake.sent for b in bs]
    assert f"q:{job_id}" in buttons and f"r:{job_id}" in buttons
    bot.on_button(f"q:{job_id}")
    assert apply_queue.list_queue()[0]["job_id"] == job_id
    bot.on_button(f"q:{job_id}")
    assert "already in the queue" in bot.fake.texts()[-1]
    bot.on_button("qp")
    assert load_config()["queue"]["paused"] is True


class FakeSession:
    def __init__(self):
        self.answers = self.code = self.confirmed = None

    def is_alive(self):
        return True

    def answer(self, answers, save):
        self.answers, self.saved = answers, save

    def give_code(self, code):
        self.code = code

    def confirm(self):
        self.confirmed = True


def test_answering_form_questions_from_the_phone(bot, monkeypatch):
    pair(bot)
    s = FakeSession()
    monkeypatch.setitem(runner.SESSIONS, 7, s)
    questions = [
        {"fid": "f1", "label": "Are you authorized to work in India? *", "kind": "choice", "options": ["Yes", "No"], "required": True},
        {"fid": "f2", "label": "Why do you want to join us?", "kind": "text", "options": [], "required": False},
        {"fid": "f3", "label": "Upload portfolio", "kind": "manual", "options": [], "required": True, "note": "fill it"},
    ]
    # run the bot's background threads immediately, so the test can follow the conversation
    monkeypatch.setattr(telegram_bot.threading, "Thread",
                        lambda target, args=(), **kw: type("T", (), {"start": lambda self: target(*args)})())
    bot.on_application_update(7, "waiting_user", "3 questions", {"title": "Dev", "company": "Acme"}, questions)
    assert "a:7:0:0" in bot.fake.sent[-1][2]                         # Yes / No buttons for the first question
    bot.on_button("a:7:0:0")                                         # tap "Yes"
    assert "Reply with your answer" in bot.fake.texts()[-1]
    bot.handle_update(msg(OWNER, "I like your product"))             # typed answer for question 2
    assert any("fill on the laptop" in t for t in bot.fake.texts())  # manual question: do it on the laptop
    bot.on_button("ad:7:1")                                          # "Fill & remember"
    assert s.answers == {"f1": "Yes", "f2": "I like your product"} and s.saved is True


def test_confirm_code_and_captcha_from_the_phone(bot, monkeypatch):
    pair(bot)
    s = FakeSession()
    monkeypatch.setitem(runner.SESSIONS, 8, s)
    job = {"title": "Dev", "company": "Acme"}
    bot.on_application_update(8, "ready_to_submit", "Check the form", job, [])
    assert bot.fake.sent[-1][2] == ["ok:8", "x:8"]
    bot.on_button("ok:8")
    assert s.confirmed
    bot.on_application_update(8, "code_needed", "Code emailed", job, [])
    bot.handle_update(msg(OWNER, "AB12CD34"))
    assert s.code == "AB12CD34"
    bot.on_application_update(8, "captcha_needed", "Solve it", job, [])
    assert "Captcha" in bot.fake.texts()[-1] and "n:8" in bot.fake.sent[-1][2]


def test_notify_is_silent_without_bot(sandbox):
    from jobbot import notify
    notify.send("hello")                                             # no bot configured: nothing happens, no error
    notify.application_update(1, "submitted", "", {"title": "x", "company": "y"}, [])
    cfg = load_config()
    cfg["telegram"]["enabled"] = False
    save_config(cfg)
    assert telegram_bot.start_bot(cfg) is None
