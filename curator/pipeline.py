"""Run the whole pipeline once: collect → classify → score → select → translate → post."""
from __future__ import annotations

import asyncio
import json
import logging
import random
from datetime import timedelta

from . import classify, collect, config as cfgmod, db, picker, post, score, translate
from .llm import ClaudeCLI

log = logging.getLogger(__name__)


def make_collector():
    cfgmod.load_env()
    return collect.TwscrapeCollector(cfgmod.DATA_DIR, proxy=cfgmod.proxy())


def make_llm(cfg: dict) -> ClaudeCLI:
    c = cfg["claude"]
    return ClaudeCLI(c.get("command", "claude"), c.get("timeout_seconds", 300))


async def post_queue(conn, cfg: dict, dry_run: bool) -> dict:
    p = cfg["posting"]
    stats = {"posted": 0, "failed": 0, "skipped_outside_window": False}
    if not picker.in_window(cfg, picker.local_now(cfg)):
        stats["skipped_outside_window"] = True
        return stats
    # picks that waited more than a day are stale news: drop them
    stale = db.iso(db.now() - timedelta(hours=24))
    conn.execute("UPDATE picks SET status='skipped', error='stale' WHERE status IN ('picked','translated') AND picked_at < ?", (stale,))
    conn.commit()
    rows = conn.execute(
        """SELECT p.*, t.url FROM picks p JOIN tweets t ON t.id=p.tweet_id
           WHERE p.status='translated' ORDER BY p.picked_at"""
    ).fetchall()
    if not rows:
        return stats
    from playwright.async_api import async_playwright

    handle = (p.get("accounts") or {}).get("persian", "").lstrip("@")
    async with async_playwright() as pw:
        fa = await post.open_context(pw, cfgmod.DATA_DIR, "persian", p.get("headless", False))
        en = await post.open_context(pw, cfgmod.DATA_DIR, "english", p.get("headless", False))
        try:
            for i, r in enumerate(rows):
                if i > 0 and not dry_run:
                    gap = p.get("min_gap_minutes", 45) + random.uniform(*p.get("jitter_minutes", [3, 20]))
                    log.info("waiting %.0f minutes before the next post", gap)
                    await asyncio.sleep(gap * 60)
                tr = json.loads(r["translation"])
                try:
                    ids = await post.quote_post(fa, r["url"], tr["posts"], handle, dry_run)
                    await post.human_pause(10, 30)
                    reposted = await post.repost(en, r["url"], dry_run)
                    conn.execute(
                        "UPDATE picks SET status=?, persian_post_ids=?, reposted=?, posted_at=?, error=NULL WHERE tweet_id=?",
                        ("dry_run" if dry_run else "posted", json.dumps(ids), int(reposted), db.iso(db.now()), r["tweet_id"]),
                    )
                    stats["posted"] += 1
                except Exception as e:
                    log.exception("posting failed for %s", r["url"])
                    conn.execute("UPDATE picks SET status='failed', error=? WHERE tweet_id=?", (str(e)[:500], r["tweet_id"]))
                    stats["failed"] += 1
                conn.commit()
        finally:
            await fa.close()
            await en.close()
    return stats


async def run_once(dry_run: bool = False, no_post: bool = False) -> dict:
    cfg = cfgmod.load_config()
    dry_run = dry_run or cfg["posting"].get("dry_run", False)
    conn = db.connect(cfgmod.DATA_DIR / "curator.db")
    started = db.iso(db.now())
    stats: dict = {}
    collector = make_collector()
    llm = make_llm(cfg)

    stats["pruned"] = db.prune(conn, cfg["collect"]["keep_days"])
    stats["collect"] = await collect.collect(conn, collector, cfg)
    stats["classify"] = classify.classify(conn, llm, cfg)
    stats["scored"] = score.score_all(conn, cfg)
    stats["replies"] = await score.check_replies(conn, collector, llm, cfg)
    stats["scored"] = score.score_all(conn, cfg)  # again, with reply splits
    stats["picked"] = [x["id"] for x in picker.choose(conn, cfg)]
    stats["translate"] = translate.translate_picks(conn, llm, cfg, cfgmod.load_style_guide())
    if not no_post:
        stats["post"] = await post_queue(conn, cfg, dry_run)

    conn.execute("INSERT INTO runs (started_at, finished_at, stats) VALUES (?,?,?)",
                 (started, db.iso(db.now()), json.dumps(stats)))
    conn.commit()
    log.info("run finished: %s", json.dumps(stats))
    return stats
