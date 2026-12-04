"""Step 2: classify tweets with a small model, in batches to save Pro usage."""
from __future__ import annotations

import json
import logging

from . import db

log = logging.getLogger(__name__)

DISCIPLINES = [
    "social_science_research", "sociology", "urban_studies", "digital_society_ai_critical_data",
    "computational_social_science", "inequality_race_gender", "political_economy_development",
    "state_studies", "political_psychology", "other",
]

PROMPT = """You screen English tweets for a Persian account that translates popular and controversial
social science tweets, written between academic and public register.

For EACH tweet below return one JSON object with:
- "id": the tweet id (string, copied exactly)
- "relevant": true if it is substantively about social science (society, politics, economy, cities,
  technology and society, inequality, the state, political psychology, or social science research)
- "discipline": one of {disciplines}
- "register": 1-5 (1 = academic jargon, 2 = accessible academic, 3 = informed public, 4 = sharp opinion, 5 = meme/hot take with no substance)
- "standalone": true if it makes sense without the rest of a thread or an image
- "abusive": true if it is mainly outrage, insults or hate rather than an argument
- "story": a 2-5 word lowercase slug for the specific subject (so two tweets on the same news item share a slug)
- "reason": max 12 words on why

Reply with ONLY a JSON array, no other text.

Tweets:
{tweets}
"""


def pending(conn, limit: int = 500) -> list:
    return conn.execute(
        """SELECT t.* FROM tweets t LEFT JOIN classifications c ON c.tweet_id=t.id
           WHERE c.tweet_id IS NULL ORDER BY t.likes DESC LIMIT ?""", (limit,)
    ).fetchall()


def build_prompt(rows) -> str:
    items = []
    for r in rows:
        item = {"id": r["id"], "author": "@" + r["author"], "text": r["text"],
                "has_image_or_video": bool(r["has_media"])}
        if r["quoted_text"]:
            item["quoting"] = r["quoted_text"][:400]
        items.append(item)
    return PROMPT.format(disciplines=", ".join(DISCIPLINES),
                         tweets=json.dumps(items, ensure_ascii=False, indent=0))


def save(conn, results: list[dict], valid_ids: set[str]) -> int:
    n = 0
    ts = db.iso(db.now())
    for r in results:
        tid = str(r.get("id", ""))
        if tid not in valid_ids:
            continue
        disc = r.get("discipline") if r.get("discipline") in DISCIPLINES else "other"
        try:
            register = int(r.get("register", 3))
        except (TypeError, ValueError):
            register = 3
        conn.execute(
            """INSERT OR REPLACE INTO classifications
               (tweet_id,relevant,discipline,register,standalone,abusive,story,reason,created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (tid, int(bool(r.get("relevant"))), disc, register, int(bool(r.get("standalone", True))),
             int(bool(r.get("abusive"))), str(r.get("story", ""))[:60], str(r.get("reason", ""))[:200], ts),
        )
        n += 1
    return n


def classify(conn, llm, cfg: dict) -> dict:
    c = cfg["claude"]
    rows = pending(conn)
    size = c.get("classify_batch_size", 40)
    stats = {"pending": len(rows), "classified": 0, "errors": 0}
    for i in range(0, len(rows), size):
        batch = rows[i : i + size]
        try:
            results = llm.ask_json(build_prompt(batch), c["classify_model"])
            if isinstance(results, dict):
                results = results.get("tweets") or [results]
            stats["classified"] += save(conn, results, {r["id"] for r in batch})
            conn.commit()
        except Exception as e:
            stats["errors"] += 1
            log.warning("classify batch failed: %s", e)
    return stats
