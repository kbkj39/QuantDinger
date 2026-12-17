"""Read-only previews of individual public X posts. No login or timeline access."""
import json
import re
from urllib.parse import urlencode, urlsplit

from bs4 import BeautifulSoup

from app.data_providers.information_feeds import public_url
from app.services.live_trading.base import get_live_trading_proxies
from app.services.research_web import fetch_public_bytes

_HOSTS = {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}
_POST = re.compile(r"/([A-Za-z0-9_]{1,15})/status/([1-9][0-9]{0,19})/?")


def _identity(url):
    parts = urlsplit(public_url(url))
    if parts.hostname not in _HOSTS:
        return None
    match = _POST.fullmatch(parts.path)
    if not match:
        raise ValueError("A public X post permalink is required")
    return match[1].lower(), match[2]


def preview_x_post(url):
    """Return None for ordinary feed URLs. Never treat a post as a recurring feed."""
    identity = _identity(url)
    if not identity:
        return None
    handle, post_id = identity
    canonical = f"https://x.com/{handle}/status/{post_id}"
    query = urlencode({"url": canonical, "omit_script": "true", "dnt": "true", "hide_thread": "true"})
    final, body = fetch_public_bytes(
        "https://publish.twitter.com/oembed?" + query, timeout=12, max_bytes=100_000,
        proxy=(get_live_trading_proxies() or {}).get("https"))
    if urlsplit(final).hostname not in {"publish.twitter.com", "publish.x.com"}:
        raise ValueError("Unexpected X embed provider")
    data = json.loads(body)
    if (not isinstance(data, dict) or data.get("type") != "rich"
            or _identity(data.get("url")) != identity or not isinstance(data.get("html"), str)):
        raise ValueError("Unavailable X post")
    author = urlsplit(public_url(data.get("author_url")))
    if author.hostname not in _HOSTS or author.path.rstrip("/").lower() != "/" + handle:
        raise ValueError("X author mismatch")
    quote = BeautifulSoup(data["html"], "html.parser").select_one("blockquote.twitter-tweet")
    paragraph = quote.find("p") if quote else None
    if paragraph is None:
        raise ValueError("Missing X post content")
    text = " ".join(paragraph.get_text(" ", strip=True).split())
    date = ""
    for anchor in quote.find_all("a", href=True, recursive=False):
        try:
            if _identity(anchor["href"]) == identity:
                date = anchor.get_text(" ", strip=True)[:50]
        except ValueError:
            continue
    return {"kind": "x_post", "verified": True, "feeds": [], "post": {
        "id": post_id, "author": author.path.strip("/"), "link": canonical,
        "date_label": date, "excerpt": text[:500], "truncated": len(text) > 500,
    }}
