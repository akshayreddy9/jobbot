"""Start JobBot.

    python run.py              normal mode
    python run.py --demo       demo mode: sample profile, fake AI, separate data folder
    python run.py --port 9000  use a different port
    python run.py --no-browser don't open the browser automatically
"""
import argparse
import os
import socket
import sys
import threading
import webbrowser


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> None:
    parser = argparse.ArgumentParser(description="JobBot - local job-application assistant")
    parser.add_argument("--demo", action="store_true", help="run with sample data and a fake AI")
    parser.add_argument("--port", type=int, help="port for the dashboard (default from config.yaml, 8765)")
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser")
    args = parser.parse_args()

    if sys.version_info < (3, 11):
        sys.exit("JobBot needs Python 3.11 or newer. Please install it from python.org.")

    # Must be set before importing jobbot, because paths.py reads it on import
    if args.demo:
        os.environ["JOBBOT_DEMO"] = "1"

    import uvicorn

    from jobbot import db, paths
    from jobbot.config import load_config
    from jobbot.logging_setup import setup_logging
    from jobbot.profile import ensure_profile_file
    from jobbot.server import create_app, startup_tasks

    paths.ensure_dirs()
    setup_logging()
    cfg = load_config()          # creates config.yaml on first run
    ensure_profile_file()        # creates profile.yaml on first run
    db.init_db()

    port = args.port or int(cfg.get("server", {}).get("port", 8765))
    url = f"http://localhost:{port}"
    open_browser = not args.no_browser and cfg.get("server", {}).get("open_browser", True)

    if port_in_use(port):
        print(f"Port {port} is already in use - JobBot is probably already running. Opening {url}")
        if open_browser:
            webbrowser.open(url)
        return

    try:
        startup_tasks()          # demo jobs / optional fetch on startup
    except Exception as e:       # never stop the app from starting
        print(f"Startup task failed (JobBot still starts): {e}")

    # Background helpers: apply queue, scheduled fetch, digest, follow-ups (scheduler) and the phone bot
    from jobbot import scheduler, state, telegram_bot
    state.BASE_URL = f"http://127.0.0.1:{port}/"
    scheduler.start()
    try:
        if telegram_bot.start_bot():
            print(f"  Telegram bot @{telegram_bot.BOT.username} is running.")
    except Exception as e:
        print(f"Telegram bot not started: {e}")

    print(f"\n  JobBot is running{' in DEMO mode' if paths.DEMO else ''}: {url}\n  Press Ctrl+C to stop.\n")
    if open_browser:
        threading.Timer(1.5, webbrowser.open, [url]).start()
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
