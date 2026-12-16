"""Feed validation, discovery and tenant-scoped polling regressions."""
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor

from app.data_providers import information_feeds as feeds
from app.services import information, research_web
from app.utils.db_postgres import PostgresCursor

URL = "https://example.org/feed"
RSS = b"""<rss><channel><title>Example</title>
<item><guid>42</guid><title>BTC report</title><link>/article</link>
<description><![CDATA[<b>Update</b>]]></description><pubDate>Tue, 01 Dec 2026 12:00:00 GMT</pubDate></item>
<item><guid>42</guid><title>Duplicate</title></item>
<item><title>Second</title><link>javascript:void(0)</link></item></channel></rss>"""


def test_rss_atom_and_discovery(monkeypatch):
    html = b'<link rel="alternate" type="application/rss+xml" href="/feed#top">'
    monkeypatch.setattr(feeds, "fetch_public_bytes", lambda url, **kw: (url, RSS if url == URL else html))
    assert feeds.discover("https://example.org") == {"verified": False, "feeds": [{"url": URL, "name": ""}]}
    feed = feeds.discover(URL)["feeds"][0]
    assert feed["count"] == 2
    assert feed["sample"][0] == dict(title="BTC report", summary="Update", link="https://example.org/article",
                                     published_at="2026-12-01T12:00:00Z")
    assert not feed["sample"][1]["link"]
    atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>a</id><title>News</title>
        <link rel="self" href="self"/><link href="post"/><updated>invalid</updated></entry></feed>"""
    item = next(iter(feeds.parse_feed(URL, atom)["items"].values()))
    assert item["link"] == "https://example.org/post" and item["published_at"] is None


@pytest.mark.parametrize("url", ["http://example.org", "https://name@example.org", "https://example.org:80",
                                 "https://example.org/?token=hidden", "https://example.org/\r\n"])
def test_reject_invalid_source_urls(url):
    with pytest.raises(ValueError):
        feeds.public_url(url)


def test_revalidate_redirect_and_reject_xml_doctype(monkeypatch):
    with pytest.raises(ValueError):
        feeds.parse_feed(URL, b'<!DOCTYPE rss><rss><channel/></rss>')
    def resolve(host, *a, **kw):
        return [(None, None, None, None, ("8.8.8.8" if host == "example.org" else "127.0.0.1", 443))]
    monkeypatch.setattr(research_web.socket, "getaddrinfo", resolve)
    response = SimpleNamespace(status=302, headers={"Location": "https://internal/"}, close=lambda: None)
    pool = SimpleNamespace(request=lambda *a, **kw: response, close=lambda: None)
    monkeypatch.setattr(research_web.urllib3, "HTTPSConnectionPool", lambda *a, **kw: pool)
    with pytest.raises(ValueError, match="public addresses"):
        feeds.read_feed(URL)


@pytest.fixture
def database(monkeypatch):
    dsn = os.environ.get("QD_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("QD_TEST_POSTGRES_DSN required")
    schema = "qd_information_test_" + uuid4().hex
    admin = psycopg2.connect(dsn)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(f"CREATE SCHEMA {schema}")

    @contextmanager
    def connect():
        native = psycopg2.connect(dsn, options=f"-c search_path={schema}")
        try:
            with native:
                yield SimpleNamespace(cursor=lambda: PostgresCursor(native.cursor(cursor_factory=RealDictCursor)))
        finally:
            native.close()

    try:
        with connect() as db:
            cur = db.cursor()
            cur.execute("CREATE TABLE qd_users (id INT PRIMARY KEY, status TEXT)")
            cur.execute("INSERT INTO qd_users VALUES (1,'active'), (2,'disabled')")
            sql = (Path(__file__).parents[1] / "migrations/20261216_information.sql").read_text()
            cur.execute(sql)
            cur.execute(sql)
        monkeypatch.setattr(information, "get_db_connection", connect)
        monkeypatch.setattr(information, "get_db_transaction", connect)
        monkeypatch.setattr(feeds, "fetch_public_bytes", lambda url, **kw: (url, RSS))
        yield connect
    finally:
        with admin.cursor() as cur:
            cur.execute(f"DROP SCHEMA {schema} CASCADE")
        admin.close()


def test_subscription_isolation_dedup_and_pause(database):
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(lambda _: information.add_source(1, {"url": URL}), range(3)))
    assert sum(row["created"] for row in rows) == 1
    source = rows[0]["source"]["id"]
    assert information.search_items(2)["items"] == []
    assert not information.update_source(2, source, {"enabled": False})
    other = information.add_source(2, {"url": URL})["source"]["id"]
    information.update_source(2, other, {"refresh": True})
    assert not information.claim_due()
    page = information.search_items(1, limit=1)
    assert page["items"][0]["title"] == "BTC report"
    assert information.search_items(1, cursor=page["next_cursor"])["items"][0]["title"] == "Second"
    assert len(information.search_items(1, keyword="btc")["items"]) == 1
    information.update_source(1, source, {"refresh": True})
    with ThreadPoolExecutor(max_workers=3) as pool:
        claims = list(filter(None, pool.map(lambda _: information.claim_due(), range(3))))
    assert len(claims) == 1
    information.update_source(1, source, {"enabled": False})
    information.finish_poll(claims[0], feeds.parse_feed(URL, RSS.replace(b"42", b"43"))["items"])
    assert not information.claim_due()
    assert len(information.search_items(1)["items"]) == 2
    information.update_source(1, source, {"enabled": True})
    assert information.poll_once()
    assert not information.poll_once()
    assert information.search_items(1, limit=1) == page


def test_expired_lease_and_failure_recovery(database, monkeypatch):
    source = information.add_source(1, {"url": URL})["source"]["id"]
    information.update_source(1, source, {"refresh": True})
    stale = information.claim_due()
    with database() as db:
        db.cursor().execute("UPDATE qd_information_sources SET lease_until=NOW()-INTERVAL '1 second'")
    fresh = information.claim_due()
    information.finish_poll(stale, None)
    assert information.list_sources(1)["items"][0]["failures"] == 0
    information.finish_poll(fresh, None)
    row = information.list_sources(1)["items"][0]
    assert row["failures"] == 1 and row["last_error"] == "feed_unavailable"
    assert (row["next_poll_at"] - row["last_poll_at"]).total_seconds() == 7200
    information.update_source(1, source, {"refresh": True})
    assert information.poll_once()
    assert information.list_sources(1)["items"][0]["failures"] == 0

    def timeout(_):
        raise TimeoutError("untrusted URL")

    monkeypatch.setattr(information, "read_feed", timeout)
    assert not information.add_source(1, {"url": URL})["created"]
    information.update_source(1, source, {"refresh": True})
    assert information.poll_once()
    assert information.list_sources(1)["items"][0]["last_error"] == "feed_timeout"


def test_public_reader_prefers_ipv4_and_checks_size_and_deadline(monkeypatch):
    monkeypatch.setattr(research_web.socket, "getaddrinfo", lambda *a, **kw: [
        (None, None, None, None, (ip, 443)) for ip in ("2001:4860:4860::8888", "8.8.8.8")])
    assert research_web.public_target(URL)[1] == "8.8.8.8"
    response = SimpleNamespace(status=200, headers={"Content-Type": "application/rss+xml"},
                               read1=lambda *a, **kw: b"x", close=lambda: None)
    pool = SimpleNamespace(request=lambda *a, **kw: response, close=lambda: None)
    monkeypatch.setattr(research_web.urllib3, "HTTPSConnectionPool", lambda *a, **kw: pool)
    with pytest.raises(ValueError, match="size limit"):
        research_web.fetch_public_bytes(URL, max_bytes=5)
    ticks = iter([0, 1, 2, 10])
    monkeypatch.setattr(research_web, "monotonic", lambda: next(ticks))
    with pytest.raises(TimeoutError):
        research_web.fetch_public_bytes(URL)


@pytest.mark.parametrize("method", [feeds.discover, feeds.read_feed])
def test_feed_proxy_pins_verified_ip_and_keeps_tls_identity(monkeypatch, method):
    from unittest.mock import Mock
    proxy = "http://user:example@proxy.test:8080"
    monkeypatch.setattr(feeds, "get_live_trading_proxies", lambda: {"https": proxy})
    dns = Mock(return_value=SimpleNamespace(status_code=200, json=lambda: {
        "Status": 0, "Answer": [{"type": 1, "data": "8.8.8.8"}]}))
    monkeypatch.setattr(research_web.requests, "get", dns)
    manager = Mock()
    monkeypatch.setattr(research_web.urllib3, "ProxyManager", manager)
    pool = manager.return_value.connection_from_host.return_value
    response = pool.request.return_value
    response.status = 200
    response.headers = {"Content-Type": "application/rss+xml"}
    response.read1.side_effect = [RSS, b""]
    assert method(URL)
    assert dns.call_args.kwargs["proxies"] == {"https": proxy}
    assert not dns.call_args.kwargs["allow_redirects"]
    assert manager.call_args.args == (proxy,)
    options = manager.call_args.kwargs
    assert options["server_hostname"] == options["assert_hostname"] == "example.org"
    assert options["cert_reqs"] == "CERT_REQUIRED"
    assert "proxy-authorization" in options["proxy_headers"]
    manager.return_value.connection_from_host.assert_called_once_with("8.8.8.8", port=443, scheme="https")
    headers = pool.request.call_args.kwargs["headers"]
    assert headers["Host"] == "example.org" and "proxy-authorization" not in headers


def test_feed_proxy_checks_every_redirect_and_never_falls_back_to_local_dns(monkeypatch):
    from unittest.mock import Mock
    monkeypatch.setattr(feeds, "get_live_trading_proxies", lambda: {"https": "http://proxy.test:8080"})
    local = Mock(side_effect=AssertionError("unexpected local DNS"))
    monkeypatch.setattr(research_web.socket, "getaddrinfo", local)
    dns = Mock(return_value=SimpleNamespace(status_code=200, json=lambda: {
        "Status": 0, "Answer": [{"type": 1, "data": "8.8.8.8"}]}))
    monkeypatch.setattr(research_web.requests, "get", dns)
    manager = Mock()
    monkeypatch.setattr(research_web.urllib3, "ProxyManager", manager)
    response = manager.return_value.connection_from_host.return_value.request.return_value
    response.status = 302
    response.headers = {"Location": "https://127.0.0.1/private"}
    with pytest.raises(ValueError, match="public addresses"):
        feeds.read_feed(URL)
    dns.return_value.json = lambda: {"Status": 0, "Answer": [
        {"type": 1, "data": "8.8.8.8"}, {"type": 1, "data": "10.0.0.1"}]}
    with pytest.raises(ValueError, match="public addresses"):
        feeds.discover(URL)
    dns.side_effect = research_web.requests.Timeout()
    with pytest.raises(ValueError, match="DNS lookup"):
        feeds.discover(URL)
    assert manager.call_count == 1
    local.assert_not_called()
