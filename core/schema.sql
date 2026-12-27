CREATE TABLE IF NOT EXISTS sources (
    source_id VARCHAR PRIMARY KEY,
    display_name VARCHAR NOT NULL,
    source_class VARCHAR NOT NULL,
    live_url VARCHAR,
    mirror_url VARCHAR,
    license VARCHAR,
    tos_notes VARCHAR,
    records_total INTEGER DEFAULT 0,
    last_ingest_at TIMESTAMP WITH TIME ZONE,
    status VARCHAR DEFAULT 'active',
    install_method VARCHAR
);

CREATE TABLE IF NOT EXISTS records (
    record_id VARCHAR PRIMARY KEY,
    source_id VARCHAR,
    source_ref VARCHAR,
    source_url VARCHAR,
    mirror_url VARCHAR,
    snapshot_at TIMESTAMP WITH TIME ZONE,
    record_date DATE,
    capture_date TIMESTAMP WITH TIME ZONE NOT NULL,
    fetch_method VARCHAR NOT NULL,
    content_hash VARCHAR,
    title VARCHAR,
    amount NUMERIC,
    currency VARCHAR,
    keep_flag BOOLEAN DEFAULT FALSE,
    extra VARCHAR
);

CREATE TABLE IF NOT EXISTS entity_mentions (
    record_id VARCHAR,
    entity_norm VARCHAR,
    entity_raw VARCHAR,
    entity_type VARCHAR,
    role VARCHAR
);

CREATE TABLE IF NOT EXISTS entities (
    entity_id VARCHAR PRIMARY KEY,
    canonical_name VARCHAR,
    entity_norm VARCHAR,
    entity_type VARCHAR,
    aliases VARCHAR,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now()
);

CREATE TABLE IF NOT EXISTS merge_events (
    merge_id VARCHAR PRIMARY KEY,
    target_entity VARCHAR NOT NULL,
    source_entity VARCHAR NOT NULL,
    reason VARCHAR,
    evidence VARCHAR,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    reverted_at TIMESTAMP WITH TIME ZONE
);

CREATE TABLE IF NOT EXISTS policies (
    policy_id VARCHAR PRIMARY KEY,
    scope VARCHAR NOT NULL,
    scope_ref VARCHAR,
    rule VARCHAR NOT NULL,
    value INTEGER,
    armed BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now()
);

CREATE TABLE IF NOT EXISTS purge_marks (
    record_id VARCHAR PRIMARY KEY,
    policy_id VARCHAR,
    marked_at TIMESTAMP WITH TIME ZONE DEFAULT now()
);

-- "Keep forever" flags live here, not on records, so a re-ingest
-- (delete + re-insert of a source's rows) can never wipe them.
CREATE TABLE IF NOT EXISTS record_keeps (
    record_id VARCHAR PRIMARY KEY,
    kept_at TIMESTAMP WITH TIME ZONE DEFAULT now()
);

CREATE TABLE IF NOT EXISTS groups (
    group_id VARCHAR PRIMARY KEY,
    name VARCHAR NOT NULL,
    definition VARCHAR,
    is_preset BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now()
);

CREATE TABLE IF NOT EXISTS saved_searches (
    search_id VARCHAR PRIMARY KEY,
    name VARCHAR NOT NULL,
    dsl VARCHAR,
    schedule VARCHAR DEFAULT 'never',
    last_run_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now()
);

CREATE TABLE IF NOT EXISTS group_members (
    group_id VARCHAR,
    record_id VARCHAR,
    added_at TIMESTAMP WITH TIME ZONE DEFAULT now()
);

-- Watchlist: names / companies / lobbyists / keywords the user flags. Any
-- record that mentions a watched entity (directly or via an entity mention) is
-- a "watch hit" and can raise a push flag / alert.
CREATE TABLE IF NOT EXISTS watchlist (
    watch_id VARCHAR PRIMARY KEY,
    name VARCHAR NOT NULL,
    entity_norm VARCHAR,
    watch_type VARCHAR DEFAULT 'keyword',
    notes VARCHAR,
    active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now()
);

CREATE TABLE IF NOT EXISTS watch_hits (
    hit_id VARCHAR PRIMARY KEY,
    watch_id VARCHAR,
    record_id VARCHAR,
    source_id VARCHAR,
    matched_entity VARCHAR,
    record_date DATE,
    amount NUMERIC,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    notified BOOLEAN DEFAULT FALSE
);

-- distinct entity names (about 1% of the mention rows) that entity search
-- resolves against instead of scanning entity_mentions per query
CREATE TABLE IF NOT EXISTS entity_norms (
    entity_norm VARCHAR NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_watch_hits_watch ON watch_hits(watch_id);
CREATE INDEX IF NOT EXISTS idx_watch_hits_rec ON watch_hits(record_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_entity_norms ON entity_norms(entity_norm);

CREATE INDEX IF NOT EXISTS idx_records_date ON records(record_date);
CREATE INDEX IF NOT EXISTS idx_records_source ON records(source_id);
CREATE INDEX IF NOT EXISTS idx_em_norm ON entity_mentions(entity_norm);
CREATE INDEX IF NOT EXISTS idx_em_record ON entity_mentions(record_id);
CREATE INDEX IF NOT EXISTS idx_purge_marks_at ON purge_marks(marked_at);
CREATE INDEX IF NOT EXISTS idx_group_members ON group_members(group_id, record_id);
