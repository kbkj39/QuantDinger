"""Synthetic posts and isolated order receipts; no broker or Codex calls."""
from pathlib import Path
import sys
import time
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from quantdinger_mcp import event_trader as trader, event_watch as watch

CONFIG = {"hypothesis": "Track a first-person fill", "accounts": ["Example"], "symbols": ["XYZ/USDT"]}


def link(seconds=5):
    return "https://x.com/Example/status/" + str((int((time.time() - seconds)*1000) - 1288834974657) << 22)


@pytest.fixture
def setup(monkeypatch):
    api = Mock(BASE_URL="local")
    api.whoami.return_value = {"user_id": 10, "scopes": ["R", "T"], "paper_only": True}
    api.get_price.return_value = {"market": "Crypto", "symbol": "XYZ/USDT", "timestamp": time.time()*1000,
                                  "price": 2.0, "source": "ticker", "quote_type": "latest_available"}
    api.get_klines.return_value = {"symbol": "XYZ/USDT", "timeframe": "1m", "klines": [
        {"time": int(time.time()), "close": 2, "volume": 10}]}
    def probe(url):
        post = dict(id=url.split("/")[-1], author="Example", excerpt="I bought XYZ", truncated=False, link=url)
        return {"verified": True, "kind": "x_post", "post": post}
    api.discover_information_feeds.side_effect = probe
    api.place_quick_order.side_effect = lambda **kw: {
        **kw, "paper": True, "status": "filled", "order_uid": "test", "fill_price": 2}
    model = Mock()
    def decide(prompt, fields, **kw):
        return {"action": "buy", "symbol": "XYZ/USDT", "post_id": fields["post_id"]["enum"][0],
                "evidence_type": "personal_disclosure", "evidence": "I bought XYZ",
                "reason": "synthetic", "invalidation": "withdrawn"}
    model.side_effect = decide
    monkeypatch.setattr(watch, "_ask", model)
    return api, model


def test_new_post_review_and_preview_do_not_submit(setup, tmp_path):
    api, model = setup
    event = link()
    report = trader.patrol(api, CONFIG, tmp_path, urls=[event])
    assert report["order"]["qty"] == 0.5 and report["status"] == "ready"
    assert trader.patrol(api, CONFIG, tmp_path, urls=[event])["status"] == "no_new_event"
    assert model.call_count == 1
    old = link(6000)
    assert trader.patrol(api, CONFIG, tmp_path, urls=[old])["status"] == "no_new_event"
    assert trader.patrol(api, CONFIG, tmp_path, urls=[old], review=True)["status"] == "review_only"
    api.place_quick_order.assert_not_called()


def test_paper_open_and_exit_are_limited_to_event_fills(setup, tmp_path):
    api, model = setup
    def run(event):
        return trader.patrol(api, CONFIG, tmp_path, urls=[event], mode="paper", size=3)
    event = link()
    assert run(event)["status"] == "filled"
    args = api.place_quick_order.call_args.kwargs
    assert args["qty"] == 1.5 and args["order_type"] == "limit"
    assert args["confirm_order"] and not args["confirm_live_trading"]
    assert run(event)["status"] == "no_new_event"
    assert run(link(4))["status"] == "one_position_limit"
    old_decide = model.side_effect
    model.side_effect = lambda *a, **kw: {**old_decide(*a, **kw), "action": "sell"}
    assert run(link(3))["status"] == "filled"
    assert run(link(2))["status"] == "no_event_position"
    assert api.place_quick_order.call_count == 2


@pytest.mark.parametrize("state", ["submitted", "partial", "timeout"])
def test_uncertain_submissions_block_automatic_retries(setup, tmp_path, state):
    api, _ = setup
    if state == "timeout":
        api.place_quick_order.side_effect = TimeoutError()
        with pytest.raises(TimeoutError):
            trader.patrol(api, CONFIG, tmp_path, urls=[link()], mode="paper")
    else:
        api.place_quick_order.side_effect = lambda **kw: {**kw, "paper": True, "status": state}
        assert trader.patrol(api, CONFIG, tmp_path, urls=[link()], mode="paper")["status"] == "reconciliation_required"
    with pytest.raises(RuntimeError, match="pending"):
        trader.patrol(api, CONFIG, tmp_path, urls=[link(1)], mode="paper")
    api.place_quick_order.assert_called_once()


def test_discovery_requires_verified_author_and_subsequent_event(setup, tmp_path):
    api, model = setup
    cfg = {**CONFIG, "accounts": []}
    old = link(5)
    model.side_effect = None
    model.return_value = {"keep": ["invented"], "reason": "no"}
    with pytest.raises(ValueError, match="handle"):
        trader.patrol(api, cfg, tmp_path, urls=[old], discover=True)
    model.return_value = {"keep": ["example"], "reason": "yes"}
    assert trader.patrol(api, cfg, tmp_path, urls=[old], discover=True)["managed"] == ["example"]
    assert trader.patrol(api, cfg, tmp_path, urls=[old], mode="paper")["status"] == "no_new_event"
    assert model.call_count == 2
    api.place_quick_order.assert_not_called()


def test_wrong_scope_and_environment_rejected(setup, tmp_path):
    api, _ = setup
    with pytest.raises(ValueError):
        trader.patrol(api, CONFIG, tmp_path, mode="live", account=1)
    api.whoami.return_value["paper_only"] = False
    with pytest.raises(ValueError):
        trader.patrol(api, CONFIG, tmp_path, mode="paper")
    with pytest.raises(ValueError):
        trader.patrol(api, CONFIG, tmp_path, mode="live", account=1)
    api.whoami.return_value["scopes"] = ["R"]
    with pytest.raises(ValueError):
        trader.patrol(api, CONFIG, tmp_path, mode="live", account=1)
    api.place_quick_order.assert_not_called()


def test_live_decline_and_disabled_switch(setup, tmp_path, monkeypatch):
    api, _ = setup
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "no")
    api.whoami.return_value["paper_only"] = False
    api.get_capabilities.return_value = {"runtime": {"live_trading_enabled": False}}
    with pytest.raises(ValueError, match="disabled"):
        trader.patrol(api, CONFIG, tmp_path, mode="live", account=1)
    api.get_capabilities.return_value["runtime"]["live_trading_enabled"] = True
    api.list_trading_accounts.return_value = [{"id": 1, "exchange_id": "okx", "environment": "live"}]
    assert trader.patrol(api, CONFIG, tmp_path, urls=[link()], mode="live", account=1)["status"] == "declined"
    api.place_quick_order.assert_not_called()


def test_stale_quote_rejected(setup, tmp_path):
    api, _ = setup
    api.get_price.return_value["timestamp"] = time.time() - 200
    with pytest.raises(ValueError, match="stale"):
        trader.patrol(api, CONFIG, tmp_path, urls=[link()], mode="paper")
    api.place_quick_order.assert_not_called()


@pytest.mark.parametrize("bad", [{"qty": 100}, {"symbol": "ETH/USDT"}, {"action": "buy\n"},
                                 {"evidence_type": "observation"}, {"evidence": "fake"}, {"evidence": "I bought"}])
def test_model_cannot_choose_size_or_invent_evidence(setup, tmp_path, bad):
    api, model = setup
    original = model.side_effect
    model.side_effect = lambda *a, **kw: {**original(*a, **kw), **bad}
    if set(bad) & {"qty", "symbol", "action"}:
        with pytest.raises(ValueError, match="decision"):
            trader.patrol(api, CONFIG, tmp_path, urls=[link()], mode="paper")
    else:
        assert trader.patrol(api, CONFIG, tmp_path, urls=[link()], mode="paper")["status"] == "insufficient_evidence"
    api.place_quick_order.assert_not_called()


def test_changed_post_cannot_submit(setup, tmp_path):
    api, _ = setup
    event = link()
    first = api.discover_information_feeds.side_effect(event)
    api.discover_information_feeds.side_effect = [first, {"verified": False}]
    assert trader.patrol(api, CONFIG, tmp_path, urls=[event], mode="paper")["status"] == "post_changed"
    api.place_quick_order.assert_not_called()


def test_bad_receipt_blocks_further_orders(setup, tmp_path):
    api, _ = setup
    original = api.place_quick_order.side_effect
    api.place_quick_order.side_effect = lambda **kw: {**original(**kw), "fill_price": 20}
    with pytest.raises(RuntimeError, match="fill"):
        trader.patrol(api, CONFIG, tmp_path, urls=[link()], mode="paper")
    with pytest.raises(RuntimeError, match="pending"):
        trader.patrol(api, CONFIG, tmp_path, urls=[link(2)], mode="paper")
    api.place_quick_order.assert_called_once()


def test_stale_bars_rejected(setup, tmp_path):
    api, _ = setup
    api.get_klines.return_value["klines"][0]["time"] -= 600
    with pytest.raises(ValueError, match="Stale"):
        trader.patrol(api, CONFIG, tmp_path, urls=[link()], mode="paper")
    api.place_quick_order.assert_not_called()


def test_simulated_live_confirmation_is_bound_to_order_and_account(setup, tmp_path, monkeypatch):
    api, _ = setup
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    api.whoami.return_value["paper_only"] = False
    api.get_capabilities.return_value = {"runtime": {"live_trading_enabled": True}}
    api.list_trading_accounts.return_value = [{"id": 1, "exchange_id": "okx", "environment": "live"}]
    api.place_quick_order.side_effect = lambda **kw: {
        **kw, "paper": False, "status": "filled", "exchange_order_id": "mock", "filled": 0.5, "avg_price": 2}
    with pytest.raises(ValueError, match="owned"):
        trader.patrol(api, CONFIG, tmp_path, urls=[link()], mode="live", account=2)
    monkeypatch.setattr("builtins.input", lambda _: "LIVE 1 buy 0.5 XYZ/USDT @ 2.0")
    assert trader.patrol(api, CONFIG, tmp_path, urls=[link()], mode="live", account=1)["status"] == "filled"
    api.place_quick_order.assert_called_once()
    args = api.place_quick_order.call_args.kwargs
    assert args["credential_id"] == 1 and args["confirm_order"] and args["confirm_live_trading"]
