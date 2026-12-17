"""One X event patrol. Only the host process can submit an explicitly authorized order."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from decimal import Decimal, ROUND_DOWN
from hashlib import sha256
import json
import math
import os
import re
from pathlib import Path
import sys
import time

from . import event_watch as watch
from .curate import _checked


def _save(path, data):
    """Persist the local consumer checkpoint before crossing the order boundary."""
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    parent = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


@contextmanager
def _lock(folder):
    import fcntl
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (folder / "patrol.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _quote(api, symbol):
    quote = _checked(api.get_price("Crypto", symbol, exchange_id="okx", market_type="spot"))
    price = float(quote["price"])
    stamp = float(quote["timestamp"])
    if stamp > 1e11:
        stamp /= 1000
    if (quote.get("symbol") != symbol or quote.get("market") != "Crypto"
            or quote.get("quote_type") != "latest_available" or quote.get("raw", {}).get("stale")
            or not math.isfinite(price) or price <= 0 or not -5 <= time.time() - stamp <= 90):
        raise ValueError("Missing, historical or stale spot quote")
    return {"price": price, "timestamp": stamp}


def _market(api, symbols):
    market = {}
    for symbol in symbols:
        quote = _quote(api, symbol)
        bars = _checked(api.get_klines("Crypto", symbol, "1m", 15, exchange_id="okx", market_type="spot"))
        if bars.get("symbol") != symbol or bars.get("timeframe") != "1m":
            raise ValueError("Unexpected market series")
        quote["bars_1m"] = [{k: float(row[k]) for k in ("time", "close", "volume")}
                            for row in bars["klines"][-15:]]
        series = quote["bars_1m"]
        if (not series or any(not all(map(math.isfinite, row.values())) or row["close"] <= 0
                              or row["volume"] < 0 for row in series)):
            raise ValueError("Missing or invalid spot bars")
        last = max(row["time"] for row in series)
        if not -5 <= time.time() - (last / 1000 if last > 1e11 else last) <= 180:
            raise ValueError("Stale spot bars")
        market[symbol] = quote
    return market


def _check_mode(api, identity, mode, account):
    if mode == "preview":
        return
    if not {"R", "T"}.issubset(identity["scopes"]) or identity.get("paper_only") is not (mode == "paper"):
        raise ValueError("Token scopes or trading environment do not match")
    if mode == "live":
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise ValueError("Live decisions require interactive order confirmation")
        if _checked(api.get_capabilities())["runtime"].get("live_trading_enabled") is not True:
            raise ValueError("Live trading is disabled")
        accounts = api.list_trading_accounts()
        if not isinstance(accounts, list) or not any(
            a["id"] == account and a["environment"] == "live" and a["exchange_id"].lower() == "okx"
            and not a.get("enable_demo_trading") for a in accounts
        ):
            raise ValueError("Expected an owned live OKX account")


def _eligible(post, config, now):
    return not post["truncated"] and 0 <= now - watch.published(post) <= config["max_age_seconds"]


def _order(api, config, decision, posts, market, positions, size):
    action, symbol = decision["action"], decision["symbol"]
    if action == "hold":
        return None, "model_hold"
    post = next(p for p in posts if p["id"] == decision["post_id"])
    if not _eligible(post, config, time.time()):
        return None, "expired_or_truncated"
    base = symbol.split("/")[0]
    asset = "(?:BTC|BITCOIN|比特币)" if base == "BTC" else re.escape(base)
    if (symbol not in market or decision["evidence"] not in post["excerpt"] or
            not re.search(rf"(?<![a-z0-9_]){asset}(?![a-z0-9_])", decision["evidence"], re.I | re.ASCII) or
            decision["evidence_type"] not in {"personal_disclosure", "official_announcement"}):
        return None, "insufficient_evidence"
    if action == "buy" and positions:
        return None, "one_position_limit"
    if action == "sell" and symbol not in positions:
        return None, "no_event_position"
    quote = _quote(api, symbol)
    price = quote["price"]
    if abs(price / market[symbol]["price"] - 1) > 0.005:
        return None, "price_moved"
    qty = (Decimal(str(size)) / Decimal(str(price))).quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)
    if action == "sell":
        qty = min(qty, Decimal(str(positions[symbol])))
    if qty <= 0:
        return None, "quantity_too_small"
    return {"market": "Crypto", "market_type": "spot", "symbol": symbol, "side": action,
            "qty": float(qty), "order_type": "limit", "limit_price": price, "leverage": 1}, "ready"


def _submit(api, mode, account, checkpoint, state, report, post, config):
    order = report["order"]
    key = "x-event-" + sha256(f"{mode}:{account}:{post['id']}".encode()).hexdigest()
    if mode == "live":
        # Never interpolate untrusted post text or a model response into the confirmation prompt.
        print(json.dumps({"live_okx_account": account, "order": order, "post": post["link"],
                          "decision": report["decision"]}, ensure_ascii=True))
        consent = f"LIVE {account} {order['side']} {order['qty']} {order['symbol']} @ {order['limit_price']}"
        if input(f"Type exactly '{consent}' to submit: ") != consent:
            return "declined"
    # The permission prompt and model inference can outlive a post or its eligibility.
    recheck = watch.preview(api, [post["link"]], [post["author"]])["posts"]
    if len(recheck) != 1 or recheck[0] != post:
        return "post_changed"
    if not _eligible(post, config, time.time()):
        return "expired"
    if abs(_quote(api, order["symbol"])["price"] / order["limit_price"] - 1) > 0.005:
        return "price_moved"
    if not _eligible(post, config, time.time()):
        return "expired"
    state["pending"] = {"key": key, "order": order, "post_id": post["id"]}
    _save(checkpoint, state)
    result = _checked(api.place_quick_order(**order, credential_id=account, idempotency_key=key,
                                            confirm_order=True, confirm_live_trading=mode == "live"))
    if result.get("paper") is not (mode == "paper") or any(
            result.get(k) != order[k] for k in ("symbol", "side", "market", "order_type", "qty", "limit_price")):
        raise RuntimeError("Unverified receipt. Reconcile the pending order before resuming.")
    status = result["status"]
    receipt = {k: result.get(k) for k in ("status", "order_uid", "exchange_order_id", "trade_id")}
    report["receipt"] = receipt
    state["pending"]["receipt"] = receipt
    if status == "filled":
        filled = float(result["qty"] if mode == "paper" else result["filled"])
        price = float(result["fill_price"] if mode == "paper" else result["avg_price"])
        if (not result.get("order_uid" if mode == "paper" else "exchange_order_id")
                or not math.isfinite(filled) or not 0 < filled <= order["qty"]
                or not math.isfinite(price) or price <= 0
                or (order["side"] == "buy" and price > order["limit_price"])
                or (order["side"] == "sell" and price < order["limit_price"])):
            raise RuntimeError("Unexpected order fill")
        receipt.update(filled=filled, price=price)
        positions = state["positions"]
        symbol = order["symbol"]
        if order["side"] == "buy":
            positions[symbol] = filled
        else:
            remaining = Decimal(str(positions[symbol])) - Decimal(str(filled))
            if remaining > 0:
                positions[symbol] = float(remaining)
            else:
                del positions[symbol]
        state.pop("pending")
        return "filled"
    if status == "rejected" and mode == "paper":
        state.pop("pending")
        return "rejected"
    return "reconciliation_required"


def patrol(api, config, root, *, urls=(), discover=False, review=False, mode="preview",
           size=1.0, account=None):
    config = watch.rules(config)
    if (mode not in {"preview", "paper", "live"} or not math.isfinite(size) or size <= 0
            or (mode == "live" and (type(account) is not int or account <= 0))
            or (mode != "live" and account is not None)
            or ((review or discover) and mode != "preview")):
        raise ValueError("Invalid event mode, account or notional")
    identity = _checked(api.whoami())
    _check_mode(api, identity, mode, account)
    tenant = sha256(f"{api.BASE_URL}:{identity['user_id']}".encode()).hexdigest()[:24]
    folder = root / tenant
    watch_id = sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:16]
    with _lock(folder):
        watchfile = folder / f"watch-{watch_id}.json"
        monitoring = json.loads(watchfile.read_text()) if watchfile.exists() else {}
        managed = monitoring.get("accounts", [])
        since = monitoring.get("since", {})
        checkpoint = folder / f"{mode}-{account}.json"
        state = (json.loads(checkpoint.read_text()) if checkpoint.exists()
                 else {"seen": {}, "positions": {}})
        if state.get("pending"):
            raise RuntimeError(f"Reconcile pending order before resuming: {checkpoint}")
        batch = watch.collect(api, config, managed, urls, discover=discover)
        posts = batch.pop("posts")
        now = time.time()
        report = {**batch, "mode": mode, "watch_id": watch_id, "observed_at": int(now)}
        if discover:
            keep, reason = watch.curate(config, managed, posts)
            report.update(managed=keep, reason=reason, status="watch_updated")
            _save(watchfile, {"accounts": keep, "reason": reason,
                              "since": {h: since.get(h, time.time()) for h in keep}})
        else:
            posts = [p for p in posts if review or (
                p["id"] not in state["seen"] and _eligible(p, config, now)
                and (p["author"].lower() in config["accounts"]
                     or watch.published(p) > since.get(p["author"].lower(), now)))]
            report.update(eligible=len(posts), status="no_new_event")
            if posts:
                market = _market(api, config["symbols"])
                decision = watch.assess(config, posts, market, state["positions"], time.time())
                post = next(p for p in posts if p["id"] == decision["post_id"])
                report.update(decision=decision, link=post["link"], published_at=int(watch.published(post)),
                              prices={k: v["price"] for k, v in market.items()})
                if review:
                    report["status"] = "review_only"
                else:
                    order, reason = _order(api, config, decision, posts, market, state["positions"], size)
                    report.update(status=reason, order=order)
                    if order and mode != "preview":
                        report["status"] = _submit(api, mode, account, checkpoint, state, report, post, config)
                    state["seen"] = {k: v for k, v in state["seen"].items() if v >= now - 86400}
                    state["seen"].update({p["id"]: now for p in posts})
                    _save(checkpoint, state)
        if report["status"] != "no_new_event":
            with (folder / "decisions.jsonl").open("a", encoding="utf-8") as out:
                print(json.dumps(report, ensure_ascii=False), file=out)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("urls", nargs="*", help="X permalinks. Omit for a Codex search.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--discover", action="store_true", help="Update the local AI-managed watchlist only.")
    group.add_argument("--review", action="store_true", help="Include old posts for analysis without orders.")
    group.add_argument("--confirm-paper", action="store_true", help="Authorize a paper-only account order.")
    group.add_argument("--live-account", type=int, help="Request an interactive live OKX confirmation.")
    parser.add_argument("--auto-manage", action="store_true", help="Curate at startup and every 24h while polling.")
    parser.add_argument("--max-usdt", type=float, help="Per-order notional, required outside preview.")
    parser.add_argument("--interval", type=int, help="Poll every N seconds (at least 60).")
    args = parser.parse_args()
    if args.auto_manage and (args.discover or args.review or args.urls or args.live_account is not None):
        parser.error("Use --auto-manage with preview or paper polling only")
    if len(args.urls) > 10 or (args.interval is not None and (
            args.interval < 60 or args.urls or args.review or args.live_account is not None)):
        parser.error("Use up to ten links or a non-live watch interval of at least 60 seconds")
    mode = "live" if args.live_account is not None else "paper" if args.confirm_paper else "preview"
    if mode != "preview" and args.max_usdt is None:
        parser.error("Provide --max-usdt explicitly to submit an order")
    from . import server
    root = Path.home() / ".local" / "state" / "quantdinger" / "event-trader"
    next_review = 0
    config = watch.rules(json.loads(args.config.read_text(encoding="utf-8")))
    while True:
        if args.auto_manage and time.monotonic() >= next_review:
            _check_mode(server, _checked(server.whoami()), mode, args.live_account)
            update = patrol(server, config, root, discover=True)
            print(json.dumps(update, ensure_ascii=False), flush=True)
            next_review = time.monotonic() + 86400
            if not update["managed"] and not config["accounts"]:
                if not args.interval:
                    break
                time.sleep(86400)
                continue
        result = patrol(server, config, root, urls=args.urls,
                        discover=args.discover, review=args.review, mode=mode,
                        size=1.0 if args.max_usdt is None else args.max_usdt, account=args.live_account)
        print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        if not args.interval:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
