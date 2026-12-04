"""Load config.yaml and the local .env (secrets)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = Path(os.environ.get("CURATOR_DATA_DIR", ROOT / "data"))


@dataclass
class ScraperAccount:
    username: str
    cookies: str = ""
    password: str = ""
    email: str = ""
    email_password: str = ""


def load_config(path: Path | None = None) -> dict:
    path = path or CONFIG_DIR / "config.yaml"
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_style_guide() -> str:
    return (CONFIG_DIR / "style_guide.md").read_text(encoding="utf-8")


def load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:  # optional in tests
        return
    load_dotenv(ROOT / ".env")


def scraper_accounts() -> list[ScraperAccount]:
    out = []
    for i in range(1, 10):
        user = os.environ.get(f"SCRAPER_{i}_USERNAME", "").strip()
        if not user:
            continue
        out.append(
            ScraperAccount(
                username=user,
                cookies=os.environ.get(f"SCRAPER_{i}_COOKIES", "").strip(),
                password=os.environ.get(f"SCRAPER_{i}_PASSWORD", "").strip(),
                email=os.environ.get(f"SCRAPER_{i}_EMAIL", "").strip(),
                email_password=os.environ.get(f"SCRAPER_{i}_EMAIL_PASSWORD", "").strip(),
            )
        )
    return out


def proxy() -> str | None:
    return os.environ.get("X_PROXY", "").strip() or None
