-- Tenant-owned subscriptions. Keep collection state separate from shared news caches.
CREATE TABLE IF NOT EXISTS qd_information_sources (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES qd_users(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    interval_minutes INTEGER NOT NULL DEFAULT 60 CHECK (interval_minutes BETWEEN 15 AND 1440),
    next_poll_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_poll_at TIMESTAMPTZ,
    last_success_at TIMESTAMPTZ,
    last_new_at TIMESTAMPTZ,
    failures INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    lease_until TIMESTAMPTZ,
    generation BIGINT NOT NULL DEFAULT 0,
    UNIQUE (user_id, url)
);
CREATE INDEX IF NOT EXISTS idx_information_due ON qd_information_sources(next_poll_at, id) WHERE enabled;

CREATE TABLE IF NOT EXISTS qd_information_items (
    id BIGSERIAL PRIMARY KEY,
    source_id BIGINT NOT NULL REFERENCES qd_information_sources(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    title TEXT NOT NULL,
    link TEXT NOT NULL,
    summary TEXT NOT NULL,
    published_at TIMESTAMPTZ,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (source_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_information_source_items ON qd_information_items(source_id, id DESC);
