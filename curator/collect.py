"""Collect tweets from X with twscrape.

Kept as a separate module with a small interface (`Collector`), so twscrape can be
swapped for Scweet or a paid service without touching the rest of the pipeline.

Note: scraping X is against X's terms of service. The scraper accounts may be
locked. Never use the posting accounts for scraping.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Iterable, Protocol

from . import config as cfgmod
from . import db

log = logging.getLogger(__name__)

TWEET_URL_RE = re.compile(r"(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/(\d+)")
LIST_URL_RE = re.compile(r"/lists/(\d+)")


class Collector(Protocol):
    async def search(self, query: str, limit: int) -> list[dict]: ...
    async def account_tweets(self, handle: str, limit: int) -> list[dict]: ...
    async def list_tweets(self, list_id: int, limit: int) -> list[dict]: ...
    async def tweet(self, tweet_id: int) -> dict | None: ...
    async def replies(self, tweet_id: int, limit: int) -> list[str]: ...


def tweet_to_dict(tw, source: str, source_detail: str | None = None) -> dict:
    """Convert a twscrape Tweet into the plain dict the DB stores."""
    media = getattr(tw, "media", None)
    has_media = bool(media and (media.photos or media.videos or media.animated))
    quoted = getattr(tw, "quotedTweet", None)
    return {
        "id": str(tw.id),
        "url": f"https://x.com/{tw.user.username}/status/{tw.id}",
        "author": tw.user.username,
        "author_name": tw.user.displayname,
        "followers": tw.user.followersCount or 0,
        "text": tw.rawContent,
        "created_at": db.iso(tw.date),
        "lang": tw.lang,
        "has_media": has_media,
        "quoted_text": quoted.rawContent if quoted else None,
        "source": source,
        "source_detail": source_detail,
        "likes": tw.likeCount or 0,
        "retweets": tw.retweetCount or 0,
        "replies": tw.replyCount or 0,
        "quotes": tw.quoteCount or 0,
        "views": tw.viewCount or 0,
        "is_reply": tw.inReplyToTweetId is not None,
        "is_retweet": tw.retweetedTweet is not None,
    }


class TwscrapeCollector:
    def __init__(self, data_dir: Path, proxy: str | None = None):
        from twscrape import API  # imported lazily so tests do not need it

        self.api = API(str(data_dir / "twscrape_accounts.db"), proxy=proxy)
        self._uid_cache: dict[str, int] = {}

    async def setup_accounts(self, accounts: Iterable[cfgmod.ScraperAccount]) -> None:
        for a in accounts:
            if a.cookies and "auth_token" in a.cookies:
                await self.api.pool.add_account_cookies(a.username, a.cookies)
            elif a.password:
                await self.api.pool.add_account(a.username, a.password, a.email, a.email_password)
        await self.api.pool.login_all()

    async def search(self, query: str, limit: int) -> list[dict]:
        out = []
        async for tw in self.api.search(query, limit=limit, kv={"product": "Top"}):
            out.append(tweet_to_dict(tw, "search", query))
        return out

    async def account_tweets(self, handle: str, limit: int) -> list[dict]:
        uid = self._uid_cache.get(handle)
        if uid is None:
            user = await self.api.user_by_login(handle)
            if not user:
                log.warning("curated account not found: @%s", handle)
                return []
            uid = self._uid_cache[handle] = user.id
        out = []
        async for tw in self.api.user_tweets(uid, limit=limit):
            out.append(tweet_to_dict(tw, "account", handle))
        return out

    async def list_tweets(self, list_id: int, limit: int) -> list[dict]:
        out = []
        async for tw in self.api.list_timeline(list_id, limit=limit):
            out.append(tweet_to_dict(tw, "list", str(list_id)))
        return out

    async def tweet(self, tweet_id: int) -> dict | None:
        tw = await self.api.tweet_details(tweet_id)
        return tweet_to_dict(tw, "manual") if tw else None

    async def replies(self, tweet_id: int, limit: int) -> list[str]:
        out = []
        async for tw in self.api.tweet_replies(tweet_id, limit=limit):
            if str(tw.id) != str(tweet_id):
                out.append(tw.rawContent)
        return out


def rotate_queries(all_queries: list[str], offset: int, n: int) -> tuple[list[str], int]:
    """Pick n queries starting at offset (wrapping), return them and the next offset."""
    if not all_queries:
        return [], 0
    n = min(n, len(all_queries))
    picked = [all_queries[(offset + i) % len(all_queries)] for i in range(n)]
    return picked, (offset + n) % len(all_queries)


def flatten_topics(topics: dict) -> list[tuple[str, str]]:
    return [(topic, q) for topic, qs in (topics or {}).items() for q in qs]


def flatten_accounts(curated: dict | list | None) -> list[str]:
    if not curated:
        return []
    if isinstance(curated, list):
        return [h.lstrip("@") for h in curated]
    return [h.lstrip("@") for group in curated.values() for h in (group or [])]


def keep(t: dict, min_likes: int) -> bool:
    return (
        t.get("lang") == "en"
        and not t.get("is_reply")
        and not t.get("is_retweet")
        and t["likes"] >= min_likes
    )


async def collect(conn, collector: Collector, cfg: dict) -> dict:
    c = cfg["collect"]
    stats = {"seen": 0, "new": 0, "errors": 0}

    def store(tweets: list[dict], min_likes: int) -> None:
        for t in tweets:
            stats["seen"] += 1
            if keep(t, min_likes) and db.upsert_tweet(conn, t):
                stats["new"] += 1

    queries = flatten_topics(cfg.get("topics"))
    offset = db.get_state(conn, "query_offset", 0)
    picked, next_offset = rotate_queries([q for _, q in queries], offset, c.get("queries_per_run", 12))
    for q in picked:
        full = f"{q} {c['search_suffix']}"
        try:
            store(await collector.search(full, c.get("per_query_limit", 10)), c["min_likes"])
        except Exception as e:  # one failing query should not stop the run
            stats["errors"] += 1
            log.warning("search failed (%s): %s", q, e)
    db.set_state(conn, "query_offset", next_offset)

    min_cur = c.get("min_likes_curated", c["min_likes"])
    for url in cfg.get("curated_lists") or []:
        m = LIST_URL_RE.search(str(url))
        if not m:
            continue
        try:
            store(await collector.list_tweets(int(m.group(1)), c.get("per_list_limit", 40)), min_cur)
        except Exception as e:
            stats["errors"] += 1
            log.warning("list failed (%s): %s", url, e)

    for handle in flatten_accounts(cfg.get("curated_accounts")):
        try:
            store(await collector.account_tweets(handle, c.get("per_account_limit", 5)), min_cur)
        except Exception as e:
            stats["errors"] += 1
            log.warning("account failed (@%s): %s", handle, e)

    conn.commit()
    return stats


async def add_manual(conn, collector: Collector, url: str) -> dict | None:
    """Add one tweet by link (used by the CLI now, the Telegram bot later)."""
    m = TWEET_URL_RE.search(url)
    if not m:
        raise ValueError(f"Not a tweet link: {url}")
    t = await collector.tweet(int(m.group(2)))
    if not t:
        return None
    t["source"] = "manual"
    db.upsert_tweet(conn, t)
    conn.commit()
    return t
