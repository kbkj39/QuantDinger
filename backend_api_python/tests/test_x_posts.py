"""Public post preview validation and extraction."""
import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from app.data_providers import x_posts


@pytest.fixture
def embed(monkeypatch):
    response = {
        "url": "https://x.com/Author/status/123",
        "author_url": "https://twitter.com/Author",
        "type": "rich",
        "html": ('<blockquote class="twitter-tweet"><p>BTC <b>report</b><script>ignored()</script></p>'
                 '<a href="https://twitter.com/Author/status/123?ref_src=a">December 1, 2026</a>'
                 '</blockquote><script>ignored()</script>'),
    }
    fetch = Mock(side_effect=lambda url, **kw: (url, json.dumps(response).encode()))
    monkeypatch.setattr(x_posts, "fetch_public_bytes", fetch)
    monkeypatch.setattr(x_posts, "get_live_trading_proxies", lambda: {"https": "http://proxy.test"})
    return response, fetch


def test_x_post_canonicalizes_legacy_permalink_and_discards_tracking(embed):
    _, fetch = embed
    probe = x_posts.preview_x_post("https://twitter.com/Author/status/123?s=20")
    assert probe["verified"] and probe["kind"] == "x_post" and not probe["feeds"]
    assert probe["post"] == {"id": "123", "author": "Author", "excerpt": "BTC report",
                             "date_label": "December 1, 2026", "link": "https://x.com/author/status/123",
                             "truncated": False}
    query = urlsplit(fetch.call_args.args[0])
    assert query.hostname == "publish.twitter.com"
    assert parse_qs(query.query)["url"] == ["https://x.com/author/status/123"]
    assert fetch.call_args.kwargs["proxy"] == "http://proxy.test"


@pytest.mark.parametrize("key,value", [
    ("url", "https://x.com/Author/status/124"), ("author_url", "https://x.com/other"),
    ("author_url", "https://x.com.example.org/Author"), ("html", "<script>bad()</script>"),
    ("type", "link"),
])
def test_mismatched_x_post_rejected(embed, key, value):
    embed[0][key] = value
    with pytest.raises(ValueError):
        x_posts.preview_x_post("https://x.com/Author/status/123")


def test_profile_not_treated_as_a_post_and_ordinary_feeds_pass_through(embed):
    assert x_posts.preview_x_post("https://example.org/feed") is None
    assert x_posts.preview_x_post("https://x.com.example.org/author/status/123") is None
    with pytest.raises(ValueError):
        x_posts.preview_x_post("https://x.com/Author")
    embed[1].assert_not_called()
