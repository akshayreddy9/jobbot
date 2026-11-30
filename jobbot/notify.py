"""Messages to the user's phone when JobBot needs them (or finished something).

Today the only channel is the private Telegram bot (jobbot/telegram_bot.py). If it isn't set up,
every function here quietly does nothing, so the rest of JobBot never depends on it.
"""
import logging
import os

log = logging.getLogger(__name__)


def _bot():
    if os.environ.get("JOBBOT_TESTING") == "1":
        return None
    from . import telegram_bot             # imported late to avoid import cycles
    bot = telegram_bot.BOT
    return bot if bot and bot.paired() else None


def send(text: str, buttons: list[list[tuple[str, str]]] | None = None) -> None:
    """Send a message in the background. buttons = rows of (label, callback data)."""
    bot = _bot()
    if bot:
        bot.send_async(text, buttons)


def application_update(app_id: int, status: str, message: str, job: dict, questions: list | None) -> None:
    """Called by the apply flow whenever its status changes."""
    bot = _bot()
    if bot:
        try:
            bot.on_application_update(app_id, status, message, job, questions or [])
        except Exception:                   # a phone message must never break an application
            log.exception("Telegram notification failed")
