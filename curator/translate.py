"""Step 5: translate picks into Persian with the stronger model and the style guide."""
from __future__ import annotations

import json
import logging

from . import db
from .text import build_posts

log = logging.getLogger(__name__)

PROMPT = """You translate English social science tweets for a Persian account. Follow this style guide exactly:

<style_guide>
{style}
</style_guide>

Tweet by @{author} ({author_name}):
<tweet>
{text}
</tweet>
{quoting}
Return ONLY a JSON object:
{{"translation": "Persian translation",
  "context": "one or two short Persian sentences of background, or null if a Persian reader does not need it",
  "hashtag": "one Persian topic hashtag from the style guide, or null"}}
"""


def translate_one(llm, cfg: dict, style: str, row) -> dict:
    quoting = f"\nIt quotes this tweet:\n<quoted>\n{row['quoted_text']}\n</quoted>\n" if row["quoted_text"] else ""
    prompt = PROMPT.format(style=style, author=row["author"], author_name=row["author_name"] or "",
                           text=row["text"], quoting=quoting)
    res = llm.ask_json(prompt, cfg["claude"]["translate_model"])
    if not isinstance(res, dict) or not str(res.get("translation", "")).strip():
        raise ValueError(f"Empty translation: {res}")
    res["posts"] = build_posts(res["translation"], res.get("context"), res.get("hashtag"))
    return res


def translate_picks(conn, llm, cfg: dict, style: str) -> dict:
    rows = conn.execute(
        "SELECT t.*, p.status FROM picks p JOIN tweets t ON t.id=p.tweet_id WHERE p.status='picked'"
    ).fetchall()
    stats = {"translated": 0, "errors": 0}
    for r in rows:
        try:
            res = translate_one(llm, cfg, style, r)
            conn.execute("UPDATE picks SET status='translated', translation=? WHERE tweet_id=?",
                         (json.dumps(res, ensure_ascii=False), r["id"]))
            stats["translated"] += 1
        except Exception as e:
            stats["errors"] += 1
            conn.execute("UPDATE picks SET error=? WHERE tweet_id=?", (str(e)[:500], r["id"]))
            log.warning("translate failed for %s: %s", r["id"], e)
        conn.commit()
    return stats
