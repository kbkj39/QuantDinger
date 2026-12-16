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
        return {"verified": True, "feeds": [{"url": url, "name": "Example", "count": 2, "sample": [sample, sample]}]}

    def ask(prompt, fields, search=False):
        if search:
            assert set(fields) == set(curate.TOPICS)
            return {"macro": ["https://example.org/home", "https://example2.org/"],
                    "onchain": ["https://a.org/feed"], "exchange": ["https://b.org/feed"],
                    "industry": ["https://b.org/feed2"], "sentiment": []}
        assert "https://example1.org/" not in prompt
        assert "https://example.org/rss" in prompt
        return {"approved": [dict(index=i, reason="Reviewed") for i in [-1, 40, 0, 0, 1, 2, 3, 4]]}

    api.discover_information_feeds.side_effect = probe
    monkeypatch.setattr(curate, "_ask", ask)
    report = {}
    preview = curate.run(api, report=report)
    assert set(report) == set(curate.TOPICS)
    assert report["macro"]["recommendation"]["url"] == "https://example.org/rss"
    assert report["industry"]["recommendation"] is None
    assert report["sentiment"]["checks"] == []
    assert [p["topic"] for p in preview if p["action"] == "add"] == ["onchain", "exchange"]
    assert len(preview) == 3
    assert all(not change["applied"] for change in preview)
    api.update_information_source.assert_not_called()
    api.add_information_source.assert_not_called()
    assert all(change["applied"] for change in curate.run(api, apply=True))
    assert api.add_information_source.call_count == 2
    assert [c.kwargs["category"] for c in api.add_information_source.call_args_list] == [
        "codex-btc:onchain", "codex-btc:exchange"]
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


def test_topic_coverage_and_per_topic_limits(monkeypatch):
    api = Mock()
    api.list_information_sources.return_value = {
        "items": [dict(id=1, url="https://existing.org/", category="codex-btc:macro", enabled=True, failures=0)],
        "next_cursor": None,
    }
    sample = dict(title="BTC", published_at=None, link="https://example.org/1")

    def probe(url):
        return {"verified": True, "feeds": [{"url": url, "name": "Feed", "count": 2, "sample": [sample] * 2}]}

    def ask(prompt, fields, search=False):
        if search:
            return {topic: [f"https://{topic}{i}.org/feed" for i in range(5)] for topic in fields}
        return {"approved": [dict(index=i, reason="Reviewed") for i in [0, 5, 2, 4, 1, 3]]}

    api.discover_information_feeds.side_effect = probe
    monkeypatch.setattr(curate, "_ask", ask)
    report = {}
    changes = curate.run(api, report=report)
    assert [c["topic"] for c in changes] == ["exchange", "sentiment"]
    assert report["macro"]["active"] == 1
    assert report["macro"]["recommendation"]["url"] == "https://macro0.org/feed"
    assert all(len(row["checks"]) == 3 for row in report.values())
    assert api.discover_information_feeds.call_count == 15
