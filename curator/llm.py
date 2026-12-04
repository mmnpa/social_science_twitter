"""Call Claude through the Claude Code CLI (`claude -p`), using the user's Pro plan.

No API key: the CLI must be installed and logged in on the machine.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


def extract_json(text: str):
    """Pull the first JSON object or array out of a model reply (tolerates ```json fences)."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
    if not starts:
        raise LLMError(f"No JSON in reply: {text[:200]}")
    start = min(starts)
    closer = "}" if text[start] == "{" else "]"
    end = text.rfind(closer)
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError as e:
        raise LLMError(f"Bad JSON in reply: {e}: {text[:200]}") from e


class ClaudeCLI:
    def __init__(self, command: str = "claude", timeout: int = 300):
        self.command = shutil.which(command) or command
        self.timeout = timeout

    def ask(self, prompt: str, model: str) -> str:
        args = [self.command, "-p", "--model", model, "--output-format", "json"]
        try:
            proc = subprocess.run(
                args, input=prompt, capture_output=True, text=True,
                encoding="utf-8", timeout=self.timeout,
            )
        except FileNotFoundError as e:
            raise LLMError("Claude Code CLI not found. Install it and run `claude` once to log in.") from e
        except subprocess.TimeoutExpired as e:
            raise LLMError("Claude timed out") from e
        if proc.returncode != 0:
            raise LLMError(f"claude exited {proc.returncode}: {(proc.stderr or proc.stdout)[:500]}")
        try:
            envelope = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return proc.stdout
        if envelope.get("is_error"):
            raise LLMError(f"Claude error: {str(envelope.get('result'))[:500]}")
        return envelope.get("result", "")

    def ask_json(self, prompt: str, model: str):
        return extract_json(self.ask(prompt, model))
