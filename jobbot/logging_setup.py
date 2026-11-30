"""Logging to data/logs/jobbot.log (and the console)."""
import logging
from logging.handlers import RotatingFileHandler

from . import paths


def setup_logging() -> None:
    paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    # Keep up to 5 files of 1 MB each so logs never fill the disk
    file_handler = RotatingFileHandler(paths.LOG_FILE, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(fmt)
    console = logging.StreamHandler()
    console.setFormatter(fmt)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers = [file_handler, console]
    # httpx logs every request at INFO, which is noisy
    logging.getLogger("httpx").setLevel(logging.WARNING)
