"""Claude via the Claude Code command line (`claude -p`).

Uses the user's own Claude Pro/Max login - no API key needed.
The prompt is sent through stdin (not as a command-line argument) so long prompts and
special characters work on Windows too.
"""
import json
import logging
import shutil
import subprocess

from .. import paths
from .base import JSON_INSTRUCTION, AIError, AIProvider, AIUsageLimitError

log = logging.getLogger(__name__)

LIMIT_WORDS = ("usage limit", "rate limit", "limit reached", "limit will reset", "quota")
LOGIN_WORDS = ("please run /login", "not logged in", "invalid api key", "authentication")


class ClaudeCodeProvider(AIProvider):
    name = "claude_code"

    def generate(self, prompt: str, system: str = "", json_mode: bool = False) -> str:
        command = self.settings.get("command") or "claude"
        exe = shutil.which(command)
        if not exe:
            raise AIError(
                "The 'claude' command was not found. Install Claude Code (https://claude.com/claude-code), "
                "run `claude` once in a terminal to log in, then try again."
            )

        # System instructions go in the same text, which avoids command-line quoting problems
        text = prompt
        if system:
            text = f"<instructions>\n{system}\n</instructions>\n\n{prompt}"
        if json_mode:
            text += "\n\n" + JSON_INSTRUCTION

        args = [exe, "-p", "--output-format", "json"]
        if self.model:
            args += ["--model", self.model]

        paths.AI_WORK_DIR.mkdir(parents=True, exist_ok=True)
        try:
            proc = subprocess.run(
                args, input=text, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=self.timeout, cwd=paths.AI_WORK_DIR,
            )
        except subprocess.TimeoutExpired as e:
            raise AIError(f"Claude did not answer within {int(self.timeout)} seconds. Try again.") from e
        except OSError as e:
            raise AIError(f"Could not start the claude command: {e}") from e

        out, err = proc.stdout.strip(), proc.stderr.strip()
        result_text, is_error = out, proc.returncode != 0
        try:
            data = json.loads(out)
            result_text = str(data.get("result") or "")
            is_error = is_error or bool(data.get("is_error"))
            # Claude Code reports tokens and (for API users) cost; keep them for the usage report
            u = data.get("usage") or {}
            self.last_usage = {
                "tokens_in": (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
                             + (u.get("cache_creation_input_tokens") or 0) or None,
                "tokens_out": u.get("output_tokens"),
                "cost_usd": data.get("total_cost_usd"),
            }
        except (ValueError, AttributeError):
            pass  # not JSON - keep the raw text for the error message

        if is_error:
            combined = f"{result_text} {err}".lower()
            log.warning("claude -p failed (code %s): %s | %s", proc.returncode, result_text[:500], err[:500])
            if any(w in combined for w in LIMIT_WORDS):
                raise AIUsageLimitError("Claude usage limit reached, try later.")
            if any(w in combined for w in LOGIN_WORDS):
                raise AIError("Claude Code is not logged in. Open a terminal, run `claude`, and log in.")
            raise AIError(f"Claude Code returned an error: {(result_text or err)[:300]}")
        return result_text
