"""Discover public Bitcoin post permalinks and verify them via the read-only Gateway."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import re
from urllib.parse import urlsplit

from .curate import _ask, _checked


def find_links(accounts):
    today = datetime.now(timezone.utc).date()
    target = ", ".join("@" + handle for handle in accounts) if accounts else (
        "Bitcoin analysts such as glassnode, CryptoQuant_com, coinmetrics, "
        "lookonchain, whale_alert, FarsideUK, BitcoinMagazine or bitcoin developers")
    result = _ask(
        f"Today is {today} UTC. Find up to 10 recent public X post permalinks from {target}. "
        "Prioritize the past week, then the past 30 days. Focus only on Bitcoin, BTC on-chain measures, "
        "ETF flows and market observations. Search articles that embed or cite posts if X is not indexed. "
        "Only return exact links actually found in public web results in the form "
        "https://x.com/handle/status/number or twitter.com equivalents. Do not guess IDs. "
        "Skip account pages. This task is only about individual public posts, not RSS feeds.",
        {"urls": {"type": "array", "items": {"type": "string"}}}, search=True)
    return result["urls"][:10]


def preview(api, urls, accounts=()):
    allowed = {handle.lower() for handle in accounts}
    seen, posts = set(), []
    for url in urls:
        if not isinstance(url, str) or len(url) > 2048:
            continue
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        if parts.scheme != "https" or parts.netloc.lower() not in {
                "x.com", "twitter.com", "www.x.com", "www.twitter.com"}:
            continue
        match = re.fullmatch(r"/([a-zA-Z0-9_]{1,15})/status/([1-9][0-9]{0,19})/?", parts.path)
        if not match:
            continue
        handle, post_id = match.groups()
        if post_id in seen or (allowed and handle.lower() not in allowed):
            continue
        seen.add(post_id)
        result = api.discover_information_feeds(f"https://x.com/{handle}/status/{post_id}")
        if result.get("error"):
            if result.get("status") != 400:
                _checked(result)
            continue
        post = result.get("post")
        if (result.get("kind") == "x_post" and result.get("verified") and post
                and post.get("id") == post_id and post["author"].lower() == handle.lower()):
            posts.append(post)
    posts.sort(key=lambda post: int(post["id"]), reverse=True)
    return {"checked": len(seen), "verified": len(posts), "posts": posts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("urls", nargs="*", help="Public X post URLs. Omit to search with Codex.")
    parser.add_argument("--account", action="append", default=[], help="Limit to an X handle (repeatable).")
    args = parser.parse_args()
    accounts = [value.removeprefix("@") for value in args.account]
    if len(accounts) > 10 or any(not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", h) for h in accounts):
        parser.error("Use up to ten X handles")
    if len(args.urls) > 10:
        parser.error("Provide up to ten post URLs")
    from . import server
    if not _checked(server.get_capabilities()).get("information", {}).get("x_post_preview"):
        parser.error("Update the Gateway to enable X post previews")
    print(json.dumps(preview(server, args.urls or find_links(accounts), accounts), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
