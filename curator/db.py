"""SQLite storage. One file, so nothing is translated or posted twice."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS tweets (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    author TEXT NOT NULL,
    author_name TEXT,
    followers INTEGER DEFAULT 0,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    lang TEXT,
    has_media INTEGER DEFAULT 0,
    quoted_text TEXT,
    source TEXT NOT NULL,          -- search | account | list | manual
    source_detail TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    likes INTEGER DEFAULT 0,
    retweets INTEGER DEFAULT 0,
    replies INTEGER DEFAULT 0,
    quotes INTEGER DEFAULT 0,
    views INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS classifications (
    tweet_id TEXT PRIMARY KEY REFERENCES tweets(id),
    relevant INTEGER,
    discipline TEXT,
    register INTEGER,
    standalone INTEGER,
    abusive INTEGER,
    story TEXT,
    reason TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS reply_analysis (
    tweet_id TEXT PRIMARY KEY REFERENCES tweets(id),
    n INTEGER,
    agree REAL,
    disagree REAL,
    attack REAL,
    summary TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS scores (
    tweet_id TEXT PRIMARY KEY REFERENCES tweets(id),
    popularity REAL,
    controversy REAL,
    final REAL,
    kind TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS picks (
    tweet_id TEXT PRIMARY KEY REFERENCES tweets(id),
    picked_at TEXT NOT NULL,
    kind TEXT,
    reason TEXT,
    status TEXT NOT NULL,          -- picked | translated | posted | failed | skipped
    translation TEXT,              -- JSON
    persian_post_ids TEXT,         -- JSON list
    reposted INTEGER DEFAULT 0,
    posted_at TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT,
    finished_at TEXT,
    stats TEXT
);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
"""


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_iso(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def upsert_tweet(conn: sqlite3.Connection, t: dict) -> bool:
    """Insert a tweet or refresh its metrics. Returns True if it is new."""
    ts = iso(now())
    existing = conn.execute("SELECT source FROM tweets WHERE id=?", (t["id"],)).fetchone()
    if existing:
        # keep the strongest source label: manual > account/list > search
        rank = {"manual": 3, "account": 2, "list": 2, "search": 1}
        source = t["source"] if rank.get(t["source"], 0) > rank.get(existing["source"], 0) else existing["source"]
        conn.execute(
            """UPDATE tweets SET likes=?, retweets=?, replies=?, quotes=?, views=?, followers=?,
               last_seen=?, source=? WHERE id=?""",
            (t["likes"], t["retweets"], t["replies"], t["quotes"], t.get("views") or 0,
             t.get("followers") or 0, ts, source, t["id"]),
        )
        return False
    conn.execute(
        """INSERT INTO tweets (id,url,author,author_name,followers,text,created_at,lang,has_media,
           quoted_text,source,source_detail,first_seen,last_seen,likes,retweets,replies,quotes,views)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (t["id"], t["url"], t["author"], t.get("author_name"), t.get("followers") or 0, t["text"],
         t["created_at"], t.get("lang"), int(bool(t.get("has_media"))), t.get("quoted_text"),
         t["source"], t.get("source_detail"), ts, ts, t["likes"], t["retweets"], t["replies"],
         t["quotes"], t.get("views") or 0),
    )
    return True


def prune(conn: sqlite3.Connection, keep_days: int) -> int:
    """Delete tweets older than keep_days that were never picked."""
    cutoff = iso(now() - timedelta(days=keep_days))
    ids = [r["id"] for r in conn.execute(
        "SELECT id FROM tweets WHERE created_at < ? AND id NOT IN (SELECT tweet_id FROM picks)", (cutoff,))]
    for table, col in (("classifications", "tweet_id"), ("reply_analysis", "tweet_id"),
                       ("scores", "tweet_id"), ("tweets", "id")):
        conn.executemany(f"DELETE FROM {table} WHERE {col}=?", [(i,) for i in ids])
    return len(ids)


def get_state(conn, key: str, default=None):
    r = conn.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return json.loads(r["value"]) if r else default


def set_state(conn, key: str, value) -> None:
    conn.execute("INSERT OR REPLACE INTO state (key,value) VALUES (?,?)", (key, json.dumps(value)))
