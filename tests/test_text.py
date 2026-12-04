from curator.text import MAX_LEN, QUOTE_RESERVE, build_posts, split_to_fit, x_length


def test_url_counts_as_23():
    assert x_length("hi https://example.com/very/long/path/that/is/long") == 3 + 23


def test_persian_weighs_one_emoji_two():
    assert x_length("سلام") == 4
    assert x_length("🔹") == 2


def test_short_post_is_single_with_context():
    posts = build_posts("ترجمه کوتاه.", "زمینه کوتاه.", "#نابرابری")
    assert len(posts) == 1
    assert "🔹 زمینه:" in posts[0] and "#نابرابری" in posts[0]


def test_long_post_becomes_chain_and_first_leaves_room_for_link():
    tr = " ".join(["این جمله‌ای نسبتاً بلند برای آزمایش است."] * 12)
    posts = build_posts(tr, "زمینه " * 30)
    assert len(posts) >= 3
    assert x_length(posts[0]) <= MAX_LEN - QUOTE_RESERVE
    assert all(x_length(p) <= MAX_LEN for p in posts)
    assert posts[-1].startswith("🔹") or any(p.startswith("🔹") for p in posts)


def test_split_to_fit_keeps_all_words():
    text = "word " * 200
    parts = split_to_fit(text.strip(), 100)
    assert " ".join(parts).split() == text.split()
