"""Step 4: decide how many tweets to post and which ones.

Threshold, not a fixed number: a tweet qualifies when its popularity or controversy
is above the chosen percentile of the past week. Daily min/max and per-run limits
keep the flow steady; diversity rules avoid repeats.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import db


def local_now(cfg: dict, now: datetime | None = None) -> datetime:
    return (now or db.now()).astimezone(ZoneInfo(cfg.get("timezone", "Asia/Tehran")))


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def in_window(cfg: dict, now_local: datetime) -> bool:
    start, end = (_t(x) for x in cfg["posting"]["window"])
    return start <= now_local.time() <= end


def is_last_run_today(cfg: dict, now_local: datetime) -> bool:
    end = _t(cfg["posting"]["window"][1])
    nxt = now_local + timedelta(hours=cfg.get("run_every_hours", 4))
    return nxt.date() != now_local.date() or nxt.time() > end


def quantile(values: list[float], q: float) -> float:
    if not values:
        return 1.0
    s = sorted(values)
    idx = q * (len(s) - 1)
    lo = int(idx)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (idx - lo)


@dataclass
class Today:
    count: int = 0
    authors: set = field(default_factory=set)
    stories: set = field(default_factory=set)
    disciplines: dict = field(default_factory=dict)
    kinds: dict = field(default_factory=dict)


def today_info(conn, cfg: dict, now_local: datetime) -> Today:
    start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    start = db.iso(start_local)
    story_cutoff = db.iso(now_local - timedelta(hours=cfg["collect"]["candidate_window_hours"]))
    info = Today()
    rows = conn.execute(
        """SELECT p.*, t.author, c.story, c.discipline FROM picks p JOIN tweets t ON t.id=p.tweet_id
           LEFT JOIN classifications c ON c.tweet_id=p.tweet_id
           WHERE p.picked_at >= ? AND p.status NOT IN ('skipped', 'dry_run')""", (story_cutoff,)).fetchall()
    for r in rows:
        if r["story"]:
            info.stories.add(r["story"])
        if r["picked_at"] >= start and r["status"] not in ("failed", "dry_run"):
            info.count += 1
            info.authors.add(r["author"].lower())
            info.disciplines[r["discipline"]] = info.disciplines.get(r["discipline"], 0) + 1
            info.kinds[r["kind"]] = info.kinds.get(r["kind"], 0) + 1
    return info


def select_from(candidates: list[dict], pool_scores: list[dict], today: Today, cfg: dict,
                now_local: datetime) -> list[dict]:
    """Pure selection logic. candidates/pool_scores are dicts with popularity, controversy,
    final, kind, author, story, discipline, id."""
    s = cfg["select"]
    if not in_window(cfg, now_local):
        return []
    cap = s.get("phase1_daily_cap") or s["daily_max"]
    cap = min(cap, s["daily_max"])
    remaining = cap - today.count
    if remaining <= 0:
        return []
    n_run = min(s.get("max_per_run", 2), remaining)

    q = s.get("percentile_threshold", 80) / 100
    thr_p = quantile([x["popularity"] for x in pool_scores], q)
    thr_c = quantile([x["controversy"] for x in pool_scores], q)

    def qualifies(x):
        return x["popularity"] >= thr_p or x["controversy"] >= thr_c

    qualified = [x for x in candidates if qualifies(x)]
    need_fill = 0
    if is_last_run_today(cfg, now_local):
        need_fill = max(0, min(s["daily_min"], cap) - today.count)
    ranked = sorted(qualified, key=lambda x: x["final"], reverse=True)
    if len(ranked) < max(need_fill, 0):
        rest = sorted([x for x in candidates if not qualifies(x)], key=lambda x: x["final"], reverse=True)
        ranked += rest
        n_run = max(n_run, min(need_fill, remaining))
    elif need_fill:
        n_run = max(n_run, min(need_fill, remaining))

    max_disc = s.get("max_per_discipline_per_day", 2)
    max_author = s.get("max_per_author_per_day", 1)
    authors = {a: 1 for a in today.authors}
    stories = set(today.stories)
    disciplines = dict(today.disciplines)
    kinds = dict(today.kinds)
    chosen = []
    while ranked and len(chosen) < n_run:
        # balance popular vs. controversial: prefer the kind we have fewer of today
        want = "popular" if kinds.get("popular", 0) <= kinds.get("controversial", 0) else "controversial"
        pick = None
        for x in ranked:
            a = x["author"].lower()
            if authors.get(a, 0) >= max_author or (x.get("story") and x["story"] in stories):
                continue
            if disciplines.get(x.get("discipline"), 0) >= max_disc:
                continue
            if pick is None:
                pick = x
            if x["kind"] == want and x["final"] >= pick["final"] * 0.9:
                pick = x
                break
        if pick is None:
            break
        ranked.remove(pick)
        chosen.append(pick)
        authors[pick["author"].lower()] = authors.get(pick["author"].lower(), 0) + 1
        if pick.get("story"):
            stories.add(pick["story"])
        disciplines[pick.get("discipline")] = disciplines.get(pick.get("discipline"), 0) + 1
        kinds[pick["kind"]] = kinds.get(pick["kind"], 0) + 1
    for x in chosen:
        x["qualified"] = qualifies(x)
    return chosen


def choose(conn, cfg: dict, now: datetime | None = None) -> list[dict]:
    from .score import pool  # local import to avoid a cycle

    now_local = local_now(cfg, now)
    rows = pool(conn, cfg)
    sc = {r["tweet_id"]: dict(r) for r in conn.execute("SELECT * FROM scores")}
    window = db.iso(now_local - timedelta(hours=cfg["collect"]["candidate_window_hours"]))
    picked = {r["tweet_id"] for r in conn.execute("SELECT tweet_id FROM picks")}
    blocked = {b.lower().lstrip("@") for b in (cfg.get("blocklist") or [])}
    pool_scores, candidates = [], []
    for r in rows:
        if r["id"] not in sc:
            continue
        x = {**sc[r["id"]], "id": r["id"], "author": r["author"], "story": r["story"],
             "discipline": r["discipline"], "text": r["text"], "class_reason": r["class_reason"],
             "reply_summary": r["reply_summary"]}
        pool_scores.append(x)
        if r["created_at"] >= window and r["id"] not in picked and r["author"].lower() not in blocked \
                and not any(b in r["text"].lower() for b in blocked):
            candidates.append(x)
    chosen = select_from(candidates, pool_scores, today_info(conn, cfg, now_local), cfg, now_local)
    ts = db.iso(db.now())
    for x in chosen:
        reason = {"kind": x["kind"], "popularity": round(x["popularity"], 3),
                  "controversy": round(x["controversy"], 3), "qualified": x["qualified"],
                  "why": x.get("class_reason"), "debate": x.get("reply_summary")}
        conn.execute("INSERT INTO picks (tweet_id,picked_at,kind,reason,status) VALUES (?,?,?,?, 'picked')",
                     (x["id"], ts, x["kind"], json.dumps(reason, ensure_ascii=False)))
    conn.commit()
    return chosen
