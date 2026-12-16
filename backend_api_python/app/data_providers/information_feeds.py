"""Public RSS/Atom adapter. Never follow links embedded in entries."""
from hashlib import sha256
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from lxml import etree

from app.data_providers.asset_events import clean_text, published_at
from app.services.live_trading.base import get_live_trading_proxies
from app.services.research_web import fetch_public_bytes


def public_url(value):
    if not isinstance(value, str) or len(value) > 2048 or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError("Invalid URL")
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.port not in (443, None) or "\\" in value
            or any(key.lower() in {"key", "token", "api_key", "apikey", "password", "access_token", "signature"}
                   for key, _ in parse_qsl(url.query, keep_blank_values=True))):
        raise ValueError("Public HTTPS URL required")
    host = url.hostname.encode("idna").decode("ascii")
    if ":" in host:
        host = f"[{host}]"
    return urlunsplit(("https", host, url.path or "/", url.query, ""))


def _link(base, value):
    try:
        return public_url(urljoin(base, value.strip())) if value.strip() else ""
    except ValueError:
        return ""


def _text(node, *names):
    for name in names:
        child = node.find("{*}" + name)
        if child is not None:
            return "".join(child.itertext()).strip()
    return ""


def parse_feed(url, body):
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
    root = etree.fromstring(body, parser)
    if root.getroottree().docinfo.doctype:
        raise ValueError("Document types are not supported")
    kind = etree.QName(root).localname
    if kind == "feed":
        container, tag = root, "entry"
    elif kind == "rss" and root.find("{*}channel") is not None:
        container, tag = root.find("{*}channel"), "item"
    else:
        raise ValueError("Expected RSS or Atom")
    items = {}
    for node in container.findall("{*}" + tag)[:100]:
        title = clean_text(_text(node, "title")[:2000])[:500]
        summary = clean_text(_text(node, "description", "summary", "content", "encoded")[:16000])[:2000]
        if not title and not summary:
            continue
        raw_link = _text(node, "link")
        for link in node.findall("{*}link"):
            if link.get("rel", "alternate") == "alternate" and link.get("href"):
                raw_link = link.get("href")
                break
        link = _link(url, raw_link)
        date = published_at(_text(node, "pubDate", "published", "updated", "date"))
        identity = _text(node, "guid", "id") or link or f"{title or summary}\n{date}"
        key = sha256(identity.encode()).hexdigest()
        items.setdefault(key, dict(title=title, link=link, summary=summary, published_at=date or None))
    return {"name": clean_text(_text(container, "title")[:1000])[:120], "url": url, "items": items}


def _fetch(url):
    proxy = (get_live_trading_proxies() or {}).get("https")
    return fetch_public_bytes(public_url(url), timeout=20, max_bytes=2_000_000, proxy=proxy)


def read_feed(url):
    final, body = _fetch(url)
    return parse_feed(public_url(final), body)


def discover(url):
    final, body = _fetch(url)
    final = public_url(final)
    try:
        feed = parse_feed(final, body)
    except (ValueError, etree.XMLSyntaxError):
        soup = BeautifulSoup(body, "html.parser")
        feeds = {}
        for link in soup.select("link[href][type][rel~=alternate]"):
            if link["type"].lower() in ("application/rss+xml", "application/atom+xml"):
                target = _link(final, link["href"])
                if target:
                    feeds[target] = {"url": target, "name": clean_text(link.get("title"))[:120]}
            if len(feeds) == 10:
                break
        return {"feeds": list(feeds.values()), "verified": False}
    return {"feeds": [{"url": final, "name": feed["name"], "count": len(feed["items"]),
                       "sample": list(feed["items"].values())[:5]}], "verified": True}
