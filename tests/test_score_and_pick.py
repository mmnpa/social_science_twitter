from datetime import datetime, timezone

from curator import db, picker, score
from curator.picker import Today, select_from
from tests.helpers import cfg, tweet


def test_percentile_ranks():
    assert score.percentile_ranks([1, 2, 3]) == [0.0, 0.5, 1.0]
    assert score.percentile_ranks([5, 5]) == [0.5, 0.5]


def test_divided_score():
    assert score.divided_score(0.5, 0.5) == 1.0
    assert score.divided_score(0.05, 0.95) < 0.2


def test_ratio_prefers_argued_tweets():
    calm = tweet(1, likes=1000, replies=20, quotes=5)
    hot = tweet(2, likes=300, replies=400, quotes=150)
    assert score.ratio_signal(hot) > score.ratio_signal(calm)


def _x(i, pop, con, author=None, story=None, disc="sociology"):
    return {"id": str(i), "popularity": pop, "controversy": con, "final": max(pop, con),
            "kind": "controversial" if con > pop else "popular", "author": author or f"a{i}",
            "story": story or f"s{i}", "discipline": disc}


def at(hour):  # Tehran local time
    return picker.local_now(cfg(), datetime(2026, 12, 4, hour - 3, 30, tzinfo=timezone.utc))


def test_outside_window_picks_nothing():
    pool = [_x(i, i / 10, 0.1) for i in range(10)]
    assert select_from(pool, pool, Today(), cfg(), at(4)) == []


def test_threshold_and_per_run_limit():
    c = cfg()
    pool = [_x(i, i / 100, 0.0) for i in range(100)]
    chosen = select_from(pool, pool, Today(), c, at(13))
    assert len(chosen) == c["select"]["max_per_run"]
    assert all(x["popularity"] >= 0.79 for x in chosen)


def test_quiet_day_gives_nothing_mid_day():
    pool = [_x(i, 0.9, 0.9) for i in range(20)]  # last week was strong
    weak = [_x(100 + i, 0.2, 0.2) for i in range(5)]
    assert select_from(weak, pool + weak, Today(), cfg(), at(13)) == []


def test_last_run_fills_daily_minimum():
    c = cfg()
    pool = [_x(i, 0.9, 0.9) for i in range(20)]
    weak = [_x(100 + i, 0.2 + i / 100, 0.2, disc=f"d{i}") for i in range(5)]
    chosen = select_from(weak, pool + weak, Today(), c, at(21))
    assert len(chosen) == c["select"]["daily_min"]


def test_daily_cap_respected():
    c = cfg()
    pool = [_x(i, 0.99, 0.99, disc=f"d{i}") for i in range(20)]
    today = Today(count=c["select"]["phase1_daily_cap"])
    assert select_from(pool, pool, today, c, at(13)) == []


def test_diversity_author_story_discipline():
    c = cfg()
    c["select"]["max_per_run"] = 5
    pool = [_x(1, 0.99, 0.1, author="same"), _x(2, 0.98, 0.1, author="same", disc="x"),
            _x(3, 0.97, 0.1, story="s1", disc="y"), _x(4, 0.96, 0.1, disc="sociology"),
            _x(5, 0.95, 0.1, disc="sociology"), _x(6, 0.94, 0.1, disc="z")]
    pool += [_x(100 + i, 0.0, 0.0, disc="filler") for i in range(30)]
    chosen = select_from(pool, pool, Today(), c, at(13))
    ids = [x["id"] for x in chosen]
    assert "1" in ids and "2" not in ids and "3" not in ids
    assert sum(1 for x in chosen if x["discipline"] == "sociology") <= 2


def test_balances_popular_and_controversial():
    c = cfg()
    pool = [_x(1, 0.99, 0.1, disc="a"), _x(2, 0.98, 0.2, disc="b"), _x(3, 0.1, 0.97, disc="c")]
    pool += [_x(100 + i, 0.0, 0.0, disc="filler") for i in range(30)]
    chosen = select_from(pool, pool, Today(), c, at(13))
    assert {x["kind"] for x in chosen} == {"popular", "controversial"}


def test_compute_scores_on_db():
    c = cfg()
    conn = db.connect(":memory:")
    for i in range(1, 11):
        db.upsert_tweet(conn, tweet(i, likes=70 + i * 50, replies=i * 5))
        conn.execute("INSERT INTO classifications VALUES (?,1,'sociology',3,1,0,?, 'r', ?)",
                     (str(i), f"s{i}", db.iso(db.now())))
    n = score.score_all(conn, c)
    assert n == 10
    vals = conn.execute("SELECT popularity, controversy FROM scores").fetchall()
    assert all(0 <= v[0] <= 1 and 0 <= v[1] <= 1 for v in vals)
