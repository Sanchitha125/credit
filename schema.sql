-- ════════════════════════════════════════
--  CreditFriends  —  Supabase SQL Schema
--  Run this ONCE in Supabase SQL Editor
-- ════════════════════════════════════════

-- 1. Users
CREATE TABLE IF NOT EXISTS users (
    id       BIGSERIAL PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password TEXT NOT NULL,
    bio      TEXT DEFAULT '',
    credits  INTEGER DEFAULT 100,
    created  TIMESTAMPTZ DEFAULT NOW()
);

-- 2. Connections  (friend relationships)
CREATE TABLE IF NOT EXISTS connections (
    id      BIGSERIAL PRIMARY KEY,
    user_a  BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_b  BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status  TEXT DEFAULT 'pending',      -- pending | accepted | rejected
    created TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(user_a, user_b)
);

-- 3. Tasks / Dares  (credit-backed requests)
CREATE TABLE IF NOT EXISTS tasks (
    id          BIGSERIAL PRIMARY KEY,
    from_user   BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    to_user     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    conn_id     BIGINT NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    description TEXT DEFAULT '',
    credits     INTEGER NOT NULL,
    status      TEXT DEFAULT 'open',    -- open | accepted | completed | rejected
    created     TIMESTAMPTZ DEFAULT NOW(),
    completed   TIMESTAMPTZ
);

-- 4. Credit increase requests (partner must acknowledge)
CREATE TABLE IF NOT EXISTS credit_requests (
    id          BIGSERIAL PRIMARY KEY,
    from_user   BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    partner_id  BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    conn_id     BIGINT NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
    amount      INTEGER NOT NULL,
    reason      TEXT NOT NULL,
    status      TEXT DEFAULT 'pending',   -- pending | approved | rejected
    created     TIMESTAMPTZ DEFAULT NOW(),
    resolved    TIMESTAMPTZ
);

-- 5. Activity feed
CREATE TABLE IF NOT EXISTS activity (
    id      BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    msg     TEXT NOT NULL,
    ts      TIMESTAMPTZ DEFAULT NOW()
);

-- ── Indexes for speed ──────────────────────
CREATE INDEX IF NOT EXISTS idx_connections_users
    ON connections(user_a, user_b);

CREATE INDEX IF NOT EXISTS idx_tasks_from ON tasks(from_user);
CREATE INDEX IF NOT EXISTS idx_tasks_to   ON tasks(to_user);
CREATE INDEX IF NOT EXISTS idx_credit_requests_partner ON credit_requests(partner_id, status);
CREATE INDEX IF NOT EXISTS idx_activity   ON activity(user_id, ts DESC);

-- ── Row Level Security ────────────────────────────
-- RLS is enabled for safety (blocks anon/public key access).
-- Our app connects via the direct PostgreSQL URL (superuser),
-- which bypasses RLS automatically — so the app works fine.
ALTER TABLE users           ENABLE ROW LEVEL SECURITY;
ALTER TABLE connections     ENABLE ROW LEVEL SECURITY;
ALTER TABLE tasks           ENABLE ROW LEVEL SECURITY;
ALTER TABLE credit_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE activity        ENABLE ROW LEVEL SECURITY;
