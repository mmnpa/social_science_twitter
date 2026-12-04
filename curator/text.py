"""X post length counting and splitting long Persian posts into a chain."""
from __future__ import annotations

import re

MAX_LEN = 280
URL_LEN = 23
URL_RE = re.compile(r"https?://\S+")
# twitter-text v3: these ranges weigh 1, everything else (CJK, emoji) weighs 2.
LIGHT_RANGES = [(0, 4351), (8192, 8205), (8208, 8223), (8242, 8247)]


def char_weight(ch: str) -> int:
    cp = ord(ch)
    return 1 if any(a <= cp <= b for a, b in LIGHT_RANGES) else 2


def x_length(text: str) -> int:
    n = 0
    pos = 0
    for m in URL_RE.finditer(text):
        n += sum(char_weight(c) for c in text[pos : m.start()]) + URL_LEN
        pos = m.end()
    n += sum(char_weight(c) for c in text[pos:])
    return n


def split_to_fit(text: str, limit: int = MAX_LEN) -> list[str]:
    """Split on sentence ends (Persian and Latin), then on spaces if still too long."""
    if x_length(text) <= limit:
        return [text]
    parts = re.split(r"(?<=[.!?؟…])\s+|\n+", text)
    out, cur = [], ""
    for p in parts:
        cand = f"{cur} {p}".strip() if cur else p
        if x_length(cand) <= limit:
            cur = cand
            continue
        if cur:
            out.append(cur)
        if x_length(p) <= limit:
            cur = p
        else:
            words, cur = p.split(" "), ""
            for w in words:
                cand = f"{cur} {w}".strip()
                if x_length(cand) <= limit:
                    cur = cand
                else:
                    out.append(cur)
                    cur = w
    if cur:
        out.append(cur)
    return out


QUOTE_RESERVE = URL_LEN + 1  # the first post carries the original tweet's link (newline + URL)


def build_posts(translation: str, context: str | None, hashtag: str | None = None,
                first_reserve: int = QUOTE_RESERVE) -> list[str]:
    """First post = translation (+ context and hashtag if they fit). Overflow becomes a chain.
    The first post leaves room for the quoted tweet's link."""
    first_limit = MAX_LEN - first_reserve
    translation = translation.strip()
    ctx = f"🔹 زمینه: {context.strip()}" if context and context.strip() else ""
    tag = hashtag.strip() if hashtag and hashtag.strip().startswith("#") else ""
    one = "\n".join(x for x in (translation, ctx, tag) if x)
    if x_length(one) <= first_limit:
        return [one]
    first = "\n".join(x for x in (translation, tag) if x)
    if x_length(first) <= first_limit:
        posts = [first]
    else:
        head = split_to_fit(first, first_limit)
        posts = [head[0]] + split_to_fit(" ".join(head[1:]))
    if ctx:
        posts += split_to_fit(ctx)
    return posts
