"""Read-only public X discovery workflow."""
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from quantdinger_mcp import x_preview


def test_only_matched_handles_and_verified_posts_survive():
    api = Mock()
    api.discover_information_feeds.side_effect = [
        {"kind": "x_post", "verified": True, "post": {"id": "23", "author": "Example"}},
        {"kind": "x_post", "verified": True, "post": {"id": "42", "author": "Other"}},
        {"error": True, "status": 400},
    ]
    report = x_preview.preview(api, [
        "https://example.org/feed", "https://x.com/Other/status/1", "https://x.com/Example",
        "https://twitter.com/Example/status/23?s=20", "https://x.com/Example/status/23",
        "https://x.com/Example/status/42", "https://x.com/Example/status/99"], ["example"])
    assert report == {"checked": 3, "verified": 1, "posts": [{"id": "23", "author": "Example"}]}
    assert api.discover_information_feeds.call_args_list[0].args == ("https://x.com/Example/status/23",)
    api.add_information_source.assert_not_called()


def test_gateway_failure_is_not_reported_as_missing_posts():
    api = Mock()
    api.discover_information_feeds.return_value = {"error": True, "status": 401}
    with pytest.raises(RuntimeError):
        x_preview.preview(api, ["https://x.com/Example/status/23"])
