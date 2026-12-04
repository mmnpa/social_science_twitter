"""Step 6: post through a real, logged-in browser (Playwright).

Persian account: quote-tweets the original with the translation (chain replies if needed).
English/personal account: reposts the original.

WARNING: X's automation rules forbid "non-API-based forms of automation, such as
scripting the X website" and accounts can be permanently suspended for it. Keep the
volume low; the delays below are there on purpose.
"""
from __future__ import annotations

import asyncio
import logging
import random
import re
from pathlib import Path
from urllib.parse import quote

log = logging.getLogger(__name__)

STATUS_RE = re.compile(r"/([A-Za-z0-9_]{1,15})/status/(\d+)")


class PostError(RuntimeError):
    pass


async def human_pause(lo: float = 2.0, hi: float = 6.0) -> None:
    await asyncio.sleep(random.uniform(lo, hi))


def profile_dir(data_dir: Path, account: str) -> Path:
    return data_dir / "profiles" / account


async def open_context(pw, data_dir: Path, account: str, headless: bool):
    d = profile_dir(data_dir, account)
    d.mkdir(parents=True, exist_ok=True)
    return await pw.chromium.launch_persistent_context(
        str(d), headless=headless, viewport={"width": 1280, "height": 900}, locale="en-US",
    )


async def login(data_dir: Path, account: str) -> None:
    """Open a visible browser so the user can log in once; the session is saved."""
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        ctx = await open_context(pw, data_dir, account, headless=False)
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto("https://x.com/login")
        print(f"Log in to the {account} account in the browser window, then close the window.")
        closed = asyncio.Event()
        ctx.on("close", lambda *_: closed.set())
        await closed.wait()


async def _click_post(page, dry_run: bool) -> None:
    btn = page.locator('[data-testid="tweetButton"]')
    await btn.wait_for(state="visible", timeout=30_000)
    await human_pause()
    if dry_run:
        log.info("[dry run] would click Post")
        return
    if await btn.is_disabled():
        raise PostError("Post button is disabled (text too long or empty?)")
    await btn.click()
    await btn.wait_for(state="detached", timeout=30_000)
    await human_pause(3, 7)


async def _latest_post_id(page, handle: str, starts_with: str, attempts: int = 3) -> str | None:
    """Find our just-made post on the profile page (retries: X can take a moment to show it)."""
    probe = starts_with.strip()[:25]
    for attempt in range(attempts):
        await page.goto(f"https://x.com/{handle}")
        await page.locator('article[data-testid="tweet"]').first.wait_for(timeout=30_000)
        await human_pause(2, 4)
        articles = page.locator('article[data-testid="tweet"]')
        for i in range(min(await articles.count(), 6)):
            art = articles.nth(i)
            text = await art.inner_text()
            if probe and probe not in text:
                continue
            hrefs = await art.locator("a[href*='/status/']").evaluate_all(
                "els => els.map(e => e.getAttribute('href'))")
            for href in hrefs:
                m = STATUS_RE.search(href or "")
                if m and m.group(1).lower() == handle.lower():
                    return m.group(2)
        await human_pause(3 + attempt * 3, 6 + attempt * 3)
    return None


async def quote_post(ctx, original_url: str, posts: list[str], handle: str, dry_run: bool) -> list[str]:
    """Quote the original with posts[0]; reply with the rest as a chain. Returns post IDs."""
    page = await ctx.new_page()
    ids: list[str] = []
    try:
        first = f"{posts[0]}\n{original_url}"
        await page.goto(f"https://x.com/intent/post?text={quote(first)}")
        await _click_post(page, dry_run)
        if dry_run:
            return ["dry-run"]
        if len(posts) == 1:
            pid = await _latest_post_id(page, handle, posts[0]) if handle else None
            return [pid] if pid else []
        if not handle:
            raise PostError("Set posting.accounts.persian in config.yaml to post chains")
        parent = await _latest_post_id(page, handle, posts[0])
        if not parent:
            raise PostError("Posted the quote but could not find it to continue the chain")
        ids.append(parent)
        for text in posts[1:]:
            await human_pause(4, 10)
            await page.goto(f"https://x.com/intent/post?in_reply_to={parent}&text={quote(text)}")
            await _click_post(page, dry_run)
            parent = await _latest_post_id(page, handle, text) or parent
            ids.append(parent)
        return ids
    finally:
        await page.close()


async def repost(ctx, original_url: str, dry_run: bool) -> bool:
    page = await ctx.new_page()
    try:
        await page.goto(original_url)
        art = page.locator('article[data-testid="tweet"]').first
        await art.wait_for(timeout=30_000)
        await human_pause()
        if await art.locator('[data-testid="unretweet"]').count():
            log.info("already reposted: %s", original_url)
            return True
        if dry_run:
            log.info("[dry run] would repost %s", original_url)
            return True
        await art.locator('[data-testid="retweet"]').click()
        confirm = page.locator('[data-testid="retweetConfirm"]')
        await confirm.wait_for(timeout=15_000)
        await human_pause(1, 3)
        await confirm.click()
        await human_pause(2, 5)
        return True
    finally:
        await page.close()
