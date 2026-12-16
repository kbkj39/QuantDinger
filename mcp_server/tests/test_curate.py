"""Offline Codex curation tests, without user credentials or a running Gateway."""
import json
from pathlib import Path
import sys
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from quantdinger_mcp import curate


def test_discovery_screening_and_managed_writes(monkeypatch):
    api = Mock()
    api.list_information_sources.return_value = {
        "items": [dict(id=n, url=f"https://example{n}.org/", category=category,
                       enabled=True, failures=5, last_success_at=None)
                  for n, category in enumerate(["personal", curate.CATEGORY], 1)],
        "next_cursor": None,
    }
    api.add_information_source.return_value = {"created": True}
    api.update_information_source.return_value = {"id": 2}
    sample = dict(title="Release", published_at=None, link="https://example.org/1")

    def probe(url):
        if url.endswith("home"):
            return {"verified": False, "feeds": [{"url": "https://example.org/rss"}]}
        return {"verified": True, "feeds": [{"url": url, "name": "Example", "sample": [sample, sample]}]}

    def ask(prompt, fields, search=False):
        if search:
            return {"urls": ["https://example.org/home", "https://example2.org/",
                             "https://a.org/feed", "https://b.org/feed", "https://b.org/feed2"]}
        assert "https://example1.org/" not in prompt
        assert "https://example.org/rss" in prompt
        return {"approved": [dict(index=i, reason="Reviewed") for i in [-1, 40, 0, 0, 1, 2, 3, 4]]}

    api.discover_information_feeds.side_effect = probe
    monkeypatch.setattr(curate, "_ask", ask)
    preview = curate.run(api)
    assert len(preview) == 3
    assert all(not change["applied"] for change in preview)
    api.update_information_source.assert_not_called()
    api.add_information_source.assert_not_called()
    assert all(change["applied"] for change in curate.run(api, apply=True))
    assert api.add_information_source.call_count == 2
    api.update_information_source.assert_called_once()
    assert api.update_information_source.call_args.args[0] == 2
    assert api.update_information_source.call_args.kwargs["enabled"] is False


def test_codex_context_excludes_gateway_token(monkeypatch):
    monkeypatch.setenv("QUANTDINGER_AGENT_TOKEN", "never-pass-this")

    def fake_run(command, **kwargs):
        assert "QUANTDINGER_AGENT_TOKEN" not in kwargs["env"]
        assert "--ignore-user-config" in command and "read-only" in command
        assert 'web_search="disabled"' in command
        assert "never-pass-this" not in kwargs["input"]
        output = Path(command[command.index("--output-last-message") + 1])
        output.write_text(json.dumps({"approved": []}))

    monkeypatch.setattr(curate.subprocess, "run", fake_run)
    assert curate._ask("Review", {"approved": {"type": "array"}}) == {"approved": []}
