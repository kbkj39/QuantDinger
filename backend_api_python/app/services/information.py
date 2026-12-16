"""Tenant subscriptions and scheduler-owned polling of public feeds."""
import threading

from urllib3.exceptions import TimeoutError as NetworkTimeout

from app.data_providers.information_feeds import read_feed, public_url
from app.utils.db import get_db_connection, get_db_transaction
from app.utils.logger import get_logger

logger = get_logger(__name__)

_FIELDS = """id, url, name, category, note, interval_minutes, enabled, next_poll_at,
             last_poll_at, last_success_at, last_new_at, failures, last_error"""


def _settings(body):
    settings = {}
    for key, size in (("name", 120), ("category", 60), ("note", 500)):
        if key in body:
            value = body[key]
            if not isinstance(value, str) or len(value) > size or "\x00" in value:
                raise ValueError("Invalid metadata")
            settings[key] = value.strip()
    if "intervalMinutes" in body:
        interval = body["intervalMinutes"]
        if type(interval) is not int or not 15 <= interval <= 1440:
            raise ValueError("Invalid interval")
        settings["interval_minutes"] = interval
    if "enabled" in body:
        if type(body["enabled"]) is not bool:
            raise ValueError("Invalid status")
        settings["enabled"] = body["enabled"]
    return settings


def _store_items(cur, source_id, items):
    if not items:
        return
    # Preserve the first observed version, including its original publication time.
    values = []
    for key, item in reversed(items.items()):
        values.extend((source_id, key, item["title"], item["link"], item["summary"], item["published_at"]))
    placeholders = ",".join(["(%s,%s,%s,%s,%s,%s)"] * len(items))
    cur.execute(f"""INSERT INTO qd_information_items
        (source_id, fingerprint, title, link, summary, published_at) VALUES {placeholders}
        ON CONFLICT (source_id, fingerprint) DO NOTHING RETURNING id""", tuple(values))
    if cur.fetchone():
        cur.execute("UPDATE qd_information_sources SET last_new_at=NOW() WHERE id=%s", (source_id,))


def add_source(user_id, body):
    if set(body) - {"url", "name", "category", "note", "intervalMinutes"}:
        raise ValueError("Unknown source field")
    settings = _settings(body)
    url = public_url(body.get("url"))
    lookup = f"SELECT {_FIELDS} FROM qd_information_sources WHERE user_id=%s AND url=%s"
    with get_db_connection() as db:
        cur = db.cursor()
        cur.execute(lookup, (user_id, url))
        existing = cur.fetchone()
        if existing:
            return {"created": False, "source": existing}
    feed = read_feed(url)  # Validate and fetch without holding a database connection.
    interval = settings.get("interval_minutes", 60)
    with get_db_transaction() as db:
        cur = db.cursor()
        cur.execute("""INSERT INTO qd_information_sources
            (user_id, url, name, category, note, interval_minutes, next_poll_at, last_poll_at, last_success_at)
            VALUES (%s,%s,%s,%s,%s,%s,NOW()+%s*INTERVAL '1 minute',NOW(),NOW())
            ON CONFLICT (user_id, url) DO NOTHING RETURNING id""",
            (user_id, url, settings.get("name") or feed["name"] or url[:120],
             settings.get("category", ""), settings.get("note", ""), interval, interval))
        row = cur.fetchone()
        if row:
            _store_items(cur, row["id"], feed["items"])
        cur.execute(lookup, (user_id, url))
        return {"created": bool(row), "source": cur.fetchone()}


def update_source(user_id, source_id, body):
    if set(body) - {"name", "category", "note", "intervalMinutes", "enabled", "refresh"}:
        raise ValueError("Unknown source field")
    settings = _settings(body)
    refresh = body.get("refresh", False)
    if type(refresh) is not bool or (not settings and not refresh) or settings.get("name") == "":
        raise ValueError("Invalid update")
    assignments = [f"{key}=%s" for key in settings]
    if refresh or settings.get("enabled") or "interval_minutes" in settings:
        assignments.append("next_poll_at=NOW()")
    # Invalidate any outstanding worker claim, including a pause during a download.
    assignments.extend(["generation=generation+1", "lease_until=NULL"])
    with get_db_transaction() as db:
        cur = db.cursor()
        cur.execute(f"""UPDATE qd_information_sources SET {', '.join(assignments)}
            WHERE id=%s AND user_id=%s RETURNING {_FIELDS}""", (*settings.values(), source_id, user_id))
        return cur.fetchone()


def _page(query, params, limit):
    with get_db_connection() as db:
        cur = db.cursor()
        cur.execute(query, (*params, limit + 1))
        rows = cur.fetchall()
        return {"items": rows[:limit], "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None}


def list_sources(user_id, cursor=0, limit=50):
    return _page(f"""SELECT {_FIELDS} FROM qd_information_sources
        WHERE user_id=%s AND id>%s ORDER BY id LIMIT %s""", (user_id, cursor), limit)


def search_items(user_id, keyword="", source_id=0, cursor=0, limit=20):
    return _page("""SELECT i.id, i.source_id, s.name AS source, s.category, i.title, i.link,
            i.summary, i.published_at, i.first_seen_at
        FROM qd_information_items i JOIN qd_information_sources s ON s.id=i.source_id
        WHERE s.user_id=%s AND (%s=0 OR i.source_id=%s) AND (%s=0 OR i.id<%s)
          AND (%s='' OR strpos(lower(i.title || ' ' || i.summary),lower(%s))>0)
        ORDER BY i.id DESC LIMIT %s""", (user_id, source_id, source_id, cursor, cursor, keyword, keyword), limit)


def claim_due():
    with get_db_transaction() as db:
        cur = db.cursor()
        cur.execute("""UPDATE qd_information_sources SET generation=generation+1,
            lease_until=NOW()+INTERVAL '2 minutes'
            WHERE id=(SELECT s.id FROM qd_information_sources s JOIN qd_users u ON u.id=s.user_id
                WHERE s.enabled AND u.status='active' AND s.next_poll_at<=NOW()
                  AND (s.lease_until IS NULL OR s.lease_until<=NOW())
                ORDER BY s.next_poll_at, s.id LIMIT 1 FOR UPDATE OF s SKIP LOCKED)
            RETURNING id, url, generation""")
        return cur.fetchone()


def finish_poll(claim, items, error_code="feed_unavailable"):
    with get_db_transaction() as db:
        cur = db.cursor()
        failed = items is None
        cur.execute("""UPDATE qd_information_sources SET
            last_poll_at=NOW(), lease_until=NULL,
            failures=CASE WHEN %s THEN failures+1 ELSE 0 END,
            last_error=%s, last_success_at=CASE WHEN %s THEN last_success_at ELSE NOW() END,
            next_poll_at=NOW()+INTERVAL '1 minute' *
                LEAST(1440, interval_minutes * CASE WHEN %s THEN (2 << LEAST(failures,6)) ELSE 1 END)
            WHERE id=%s AND generation=%s AND enabled AND lease_until>NOW() RETURNING id""",
            (failed, error_code if failed else "", failed, failed, claim["id"], claim["generation"]))
        if cur.fetchone() and not failed:
            _store_items(cur, claim["id"], items)


def poll_once():
    claim = claim_due()
    if not claim:
        return False
    try:
        items = read_feed(claim["url"])["items"]
    except (TimeoutError, NetworkTimeout):
        finish_poll(claim, None, "feed_timeout")
    except (ValueError, SyntaxError):
        finish_poll(claim, None, "feed_rejected")
    except Exception:
        # Do not persist network errors containing untrusted URLs or response bodies.
        finish_poll(claim, None)
    else:
        finish_poll(claim, items)
    return True


def start_information_worker(stop):
    def run():
        while not stop.is_set():
            try:
                busy = poll_once()
            except Exception:
                logger.error("Information collection cycle failed")
                busy = False
            stop.wait(1 if busy else 20)

    threading.Thread(target=run, name="InformationCollector", daemon=True).start()
