import asyncio
import json
from datetime import datetime, timezone

from curator import classify, collect, db, picker, score, translate
from curator.llm import extract_json
from tests.helpers import FakeCollector, FakeLLM, cfg, tweet


def test_extract_json_variants():
    assert extract_json('```json\n[{"a": 1}]\n```') == [{"a": 1}]
    assert extract_json('Sure! {"a": 2} done') == {"a": 2}


def test_collect_filters_and_dedupes():
    c = cfg()
    tweets = [tweet(1), tweet(2, likes=10), {**tweet(3), "lang": "fr"}, {**tweet(4), "is_reply": True}]
    conn = db.connect(":memory:")
    fc = FakeCollector(tweets)
    s1 = asyncio.run(collect.collect(conn, fc, c))
    s2 = asyncio.run(collect.collect(conn, fc, c))
    assert s1["new"] == 1 and s2["new"] == 0
    assert all(q.endswith(c["collect"]["search_suffix"]) for q in fc.queries)


def test_query_rotation_wraps():
    picked, nxt = collect.rotate_queries(["a", "b", "c"], 2, 2)
    assert picked == ["c", "a"] and nxt == 1


def test_manual_add_marks_source():
    conn = db.connect(":memory:")
    fc = FakeCollector([tweet(7)])
    t = asyncio.run(collect.add_manual(conn, fc, "https://x.com/a7/status/7"))
    assert t and conn.execute("SELECT source FROM tweets WHERE id='7'").fetchone()[0] == "manual"


def test_end_to_end_until_translation(monkeypatch):
    c = cfg()
    conn = db.connect(":memory:")
    tweets = [tweet(i, likes=70 + i * 40, replies=5 + i * 8, quotes=i) for i in range(1, 31)]
    replies = {str(i): [f"reply {k}" for k in range(8)] for i in range(1, 31)}
    fc, llm = FakeCollector(tweets, replies), FakeLLM()
    c["collect"]["per_query_limit"] = 30
    asyncio.run(collect.collect(conn, fc, c))
    st = classify.classify(conn, llm, c)
    assert st["classified"] == 30
    score.score_all(conn, c)
    rs = asyncio.run(score.check_replies(conn, fc, llm, c))
    assert rs["checked"] > 0
    score.score_all(conn, c)
    at_13 = datetime(2026, 12, 4, 9, 30, tzinfo=timezone.utc)  # 13:00 Tehran
    monkeypatch.setattr(db, "now", lambda: at_13)
    chosen = picker.choose(conn, c, at_13)
    assert 1 <= len(chosen) <= c["select"]["max_per_run"]
    tr = translate.translate_picks(conn, llm, c, "STYLE")
    assert tr["translated"] == len(chosen)
    row = conn.execute("SELECT translation FROM picks WHERE status='translated'").fetchone()
    posts = json.loads(row[0])["posts"]
    assert posts and "🔹 زمینه:" in posts[0]
    # picking again in the same run slot must not re-pick the same tweets
    again = picker.choose(conn, c, at_13)
    assert not {x["id"] for x in again} & {x["id"] for x in chosen}
