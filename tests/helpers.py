from datetime import timedelta

from curator import db
from curator.config import load_config


def cfg():
    c = load_config()
    c["posting"]["accounts"] = {"persian": "fa_test", "english": "en_test"}
    return c


def tweet(i, likes=100, replies=10, quotes=2, retweets=10, followers=5000, hours_ago=5,
          author=None, source="search", text=None):
    return {
        "id": str(i), "url": f"https://x.com/a{i}/status/{i}", "author": author or f"a{i}",
        "author_name": f"Author {i}", "followers": followers,
        "text": text or f"A tweet about inequality number {i}",
        "created_at": db.iso(db.now() - timedelta(hours=hours_ago)), "lang": "en",
        "has_media": False, "quoted_text": None, "source": source, "source_detail": None,
        "likes": likes, "retweets": retweets, "replies": replies, "quotes": quotes, "views": likes * 50,
        "is_reply": False, "is_retweet": False,
    }


class FakeCollector:
    def __init__(self, tweets, replies=None):
        self.tweets = tweets
        self._replies = replies or {}
        self.queries = []

    async def search(self, query, limit):
        self.queries.append(query)
        return self.tweets[:limit]

    async def account_tweets(self, handle, limit):
        return []

    async def list_tweets(self, list_id, limit):
        return []

    async def tweet(self, tweet_id):
        return next((dict(t) for t in self.tweets if t["id"] == str(tweet_id)), None)

    async def replies(self, tweet_id, limit):
        return self._replies.get(str(tweet_id), [])


class FakeLLM:
    """Answers classify / reply / translate prompts with canned JSON."""

    def __init__(self):
        self.calls = []

    def ask_json(self, prompt, model):
        import json
        import re
        self.calls.append((model, prompt[:60]))
        if "screen English tweets" in prompt:
            ids = re.findall(r'"id": "(\d+)"', prompt)
            return [{"id": i, "relevant": True, "discipline": "sociology" if int(i) % 2 else "urban_studies",
                     "register": 3, "standalone": True, "abusive": False, "story": f"story-{i}",
                     "reason": "test"} for i in ids]
        if "sample of its replies" in prompt:
            ids = re.findall(r'"id": "(\d+)"', prompt)
            return [{"id": i, "agree": 0.5, "disagree": 0.5, "attack": 0.1, "summary": "split"} for i in ids]
        return {"translation": "این یک ترجمهٔ آزمایشی است.", "context": "زمینهٔ کوتاه.", "hashtag": "#جامعه‌شناسی"}
