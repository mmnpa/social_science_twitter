"""Step 3: score popularity and controversy separately.

Both scores are 0..1 and relative to the past week's pool, so "high" always means
"high compared with what this kind of tweet usually gets".
"""
from __future__ import annotations

import json
import logging
import math
from bisect import bisect_left, bisect_right
from datetime import timedelta

from . import db

log = logging.getLogger(__name__)


def percentile_ranks(values: list[float]) -> list[float]:
    """Mid-rank percentile of each value within the list, in 0..1."""
    if not values:
        return []
    s = sorted(values)
    n = len(s)
    if n == 1:
        return [0.5]
    return [((bisect_left(s, v) + bisect_right(s, v) - 1) / 2) / (n - 1) for v in values]


def engagement(r) -> int:
    return r["likes"] + r["retweets"] + r["quotes"] + r["replies"]


def age_hours(r, now=None) -> float:
    now = now or db.now()
    return max((now - db.parse_iso(r["created_at"])).total_seconds() / 3600, 1.0)


def popularity_components(r, now=None) -> tuple[float, float, float]:
    # engagement relative to audience (smoothed so tiny accounts do not explode)
    eng_rate = engagement(r) / math.sqrt((r["followers"] or 0) + 1000)
    velocity = r["likes"] / age_hours(r, now)
    views = math.log1p(r["views"] or 0)
    return eng_rate, velocity, views


def ratio_signal(r) -> float:
    """Replies and quotes relative to likes: people arguing, not just agreeing."""
    return (r["replies"] + 1.5 * r["quotes"]) / (r["likes"] + r["retweets"] + 10)


def divided_score(agree: float, disagree: float) -> float:
    """1.0 when replies split 50/50, 0.0 when everyone agrees or everyone attacks."""
    total = agree + disagree
    if total <= 0:
        return 0.0
    return 1.0 - abs(agree / total - 0.5) * 2


def pool(conn, cfg: dict) -> list:
    """Relevant, usable tweets from the last keep_days (the comparison pool)."""
    cutoff = db.iso(db.now() - timedelta(days=cfg["collect"]["keep_days"]))
    keep = cfg["select"].get("register_keep", [2, 3, 4])
    marks = ",".join("?" * len(keep))
    return conn.execute(
        f"""SELECT t.*, c.discipline, c.register, c.story, c.reason AS class_reason,
                   ra.agree, ra.disagree, ra.attack, ra.summary AS reply_summary
            FROM tweets t JOIN classifications c ON c.tweet_id=t.id
            LEFT JOIN reply_analysis ra ON ra.tweet_id=t.id
            WHERE t.created_at >= ? AND c.relevant=1 AND c.abusive=0 AND c.standalone=1
              AND c.register IN ({marks})""",
        (cutoff, *keep),
    ).fetchall()


def compute_scores(rows, cfg: dict, now=None) -> dict[str, dict]:
    if not rows:
        return {}
    comps = [popularity_components(r, now) for r in rows]
    p_eng = percentile_ranks([c[0] for c in comps])
    p_vel = percentile_ranks([c[1] for c in comps])
    p_view = percentile_ranks([c[2] for c in comps])
    p_ratio = percentile_ranks([ratio_signal(r) for r in rows])
    cur_boost = cfg.get("curated_boost", 1.0)
    man_boost = cfg.get("manual_boost", 1.0)
    out = {}
    for i, r in enumerate(rows):
        pop = 0.45 * p_eng[i] + 0.35 * p_vel[i] + 0.20 * p_view[i]
        if r["agree"] is not None:
            div = divided_score(r["agree"], r["disagree"])
            contro = 0.5 * p_ratio[i] + 0.5 * div
        else:
            contro = 0.85 * p_ratio[i]  # unchecked: slight discount
        boost = man_boost if r["source"] == "manual" else cur_boost if r["source"] in ("account", "list") else 1.0
        kind = "controversial" if contro > pop else "popular"
        out[r["id"]] = {"popularity": pop, "controversy": contro,
                        "final": max(pop, contro) * boost, "kind": kind}
    return out


def save_scores(conn, scores: dict[str, dict]) -> None:
    ts = db.iso(db.now())
    conn.executemany(
        "INSERT OR REPLACE INTO scores (tweet_id,popularity,controversy,final,kind,updated_at) VALUES (?,?,?,?,?,?)",
        [(k, v["popularity"], v["controversy"], v["final"], v["kind"], ts) for k, v in scores.items()],
    )
    conn.commit()


REPLY_PROMPT = """For each tweet below you get the tweet and a sample of its replies.
Estimate the share of replies that AGREE with the tweet, DISAGREE with it, and that are
personal ATTACKS on the author (attacks also count inside disagree). Shares are 0..1.
Return ONLY a JSON array of objects: {{"id": "...", "agree": 0.0, "disagree": 0.0, "attack": 0.0,
"summary": "max 15 words on what people argue about"}}.

{items}
"""


async def check_replies(conn, collector, llm, cfg: dict) -> dict:
    """Fetch replies for the most argued-over new candidates and judge the split."""
    s = cfg.get("scoring", {})
    top_n = s.get("reply_check_top_n", 15)
    per = s.get("replies_per_tweet", 20)
    window = db.iso(db.now() - timedelta(hours=cfg["collect"]["candidate_window_hours"]))
    rows = [r for r in pool(conn, cfg) if r["created_at"] >= window and r["agree"] is None]
    rows.sort(key=ratio_signal, reverse=True)
    rows = [r for r in rows if r["replies"] >= 10][:top_n]
    stats = {"checked": 0, "errors": 0}
    items = []
    for r in rows:
        try:
            replies = await collector.replies(int(r["id"]), per)
        except Exception as e:
            stats["errors"] += 1
            log.warning("replies failed for %s: %s", r["id"], e)
            continue
        if len(replies) >= 5:
            items.append({"id": r["id"], "tweet": r["text"], "replies": [x[:280] for x in replies[:per]]})
    for i in range(0, len(items), 5):
        chunk = items[i : i + 5]
        try:
            res = llm.ask_json(REPLY_PROMPT.format(items=json.dumps(chunk, ensure_ascii=False)),
                               cfg["claude"]["reply_model"])
        except Exception as e:
            stats["errors"] += 1
            log.warning("reply analysis failed: %s", e)
            continue
        ids = {it["id"]: len(it["replies"]) for it in chunk}
        for x in res if isinstance(res, list) else []:
            tid = str(x.get("id"))
            if tid in ids:
                conn.execute(
                    "INSERT OR REPLACE INTO reply_analysis (tweet_id,n,agree,disagree,attack,summary,created_at) VALUES (?,?,?,?,?,?,?)",
                    (tid, ids[tid], float(x.get("agree", 0)), float(x.get("disagree", 0)),
                     float(x.get("attack", 0)), str(x.get("summary", ""))[:200], db.iso(db.now())),
                )
                stats["checked"] += 1
        conn.commit()
    return stats


def score_all(conn, cfg: dict) -> int:
    rows = pool(conn, cfg)
    scores = compute_scores(rows, cfg)
    save_scores(conn, scores)
    return len(scores)
