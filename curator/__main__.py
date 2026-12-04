"""Command line: python -m curator <command>"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time

from . import config as cfgmod


def setup_logging() -> None:
    cfgmod.DATA_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(),
                  logging.FileHandler(cfgmod.DATA_DIR / "curator.log", encoding="utf-8")],
    )


class RunLock:
    """Stops two runs overlapping (a run can last an hour while it spaces out posts)."""

    def __init__(self, path, stale_seconds=4 * 3600):
        self.path, self.stale = path, stale_seconds

    def __enter__(self):
        if self.path.exists() and time.time() - self.path.stat().st_mtime < self.stale:
            raise SystemExit("Another run is still going (data/run.lock). Exiting.")
        self.path.write_text(str(os.getpid()))
        return self

    def __exit__(self, *exc):
        self.path.unlink(missing_ok=True)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="curator", description="Social Science Tweet Curator")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup", help="register the scraper accounts from .env with twscrape")
    lg = sub.add_parser("login", help="log in once to a posting account in a browser window")
    lg.add_argument("account", choices=["persian", "english"])
    rn = sub.add_parser("run", help="run the pipeline once")
    rn.add_argument("--dry-run", action="store_true", help="do everything except clicking Post/Repost")
    rn.add_argument("--no-post", action="store_true", help="stop after translating")
    ad = sub.add_parser("add", help="add a tweet by link (manual pick, gets a ranking boost)")
    ad.add_argument("url")
    sub.add_parser("status", help="show today's picks and the last run")
    args = ap.parse_args(argv)

    setup_logging()
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")

    if args.cmd == "setup":
        from .pipeline import make_collector
        accounts = cfgmod.scraper_accounts()
        if not accounts:
            raise SystemExit("No SCRAPER_n_USERNAME in .env. Copy .env.example to .env and fill it in.")
        asyncio.run(make_collector().setup_accounts(accounts))
        print(f"Registered {len(accounts)} scraper account(s).")
    elif args.cmd == "login":
        from . import post
        asyncio.run(post.login(cfgmod.DATA_DIR, args.account))
    elif args.cmd == "run":
        from .pipeline import run_once
        with RunLock(cfgmod.DATA_DIR / "run.lock"):
            stats = asyncio.run(run_once(dry_run=args.dry_run, no_post=args.no_post))
        print(json.dumps(stats, indent=2, ensure_ascii=False))
    elif args.cmd == "add":
        from . import collect, db
        from .pipeline import make_collector
        conn = db.connect(cfgmod.DATA_DIR / "curator.db")
        t = asyncio.run(collect.add_manual(conn, make_collector(), args.url))
        print("Added." if t else "Tweet not found.")
    elif args.cmd == "status":
        from . import db
        conn = db.connect(cfgmod.DATA_DIR / "curator.db")
        for r in conn.execute(
            """SELECT p.status, p.kind, p.picked_at, t.url, p.translation, p.error FROM picks p
               JOIN tweets t ON t.id=p.tweet_id ORDER BY p.picked_at DESC LIMIT 15"""):
            tr = json.loads(r["translation"]) if r["translation"] else {}
            print(f"[{r['status']}] {r['kind']} {r['picked_at']} {r['url']}")
            for i, p in enumerate(tr.get("posts", []), 1):
                print(f"   {i}. {p}")
            if r["error"]:
                print(f"   error: {r['error']}")
        last = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        if last:
            print("Last run:", last["finished_at"], last["stats"])


if __name__ == "__main__":
    main()
