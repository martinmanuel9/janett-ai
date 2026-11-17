-- The SQLite schema of a slice 5 janett-ai database: `_SCHEMA` from `src/janett_ai/core/store.py` at 3d0bf58,
-- with every `_ADDED_COLUMNS` column in place. DDL only. The vec0 tables need the sqlite-vec extension and are left
-- out; the migration skips them like the FTS5 tables.
CREATE TABLE requirements (
    id TEXT PRIMARY KEY,
    grp INTEGER NOT NULL,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    drafting TEXT NOT NULL
);
CREATE TABLE rules (
    id TEXT NOT NULL,
    version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'reviewed', 'approved', 'retired')),
    author TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (id, version)
);
CREATE TABLE skills (
    name TEXT NOT NULL,
    version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'reviewed', 'approved', 'retired')),
    body TEXT NOT NULL,
    PRIMARY KEY (name, version)
);
CREATE TABLE critiques (
    id INTEGER PRIMARY KEY,
    rule_id TEXT NOT NULL,
    rule_version INTEGER NOT NULL,
    verdict TEXT NOT NULL,
    remarks TEXT NOT NULL,
    FOREIGN KEY (rule_id, rule_version) REFERENCES rules (id, version)
);
CREATE TABLE captures (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    pcap BLOB NOT NULL,
    planted TEXT,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    protocol TEXT NOT NULL DEFAULT 'dis',
    format TEXT NOT NULL DEFAULT 'pcap',
    labels TEXT,
    packets INTEGER,
    fault_kinds TEXT
);
CREATE TABLE runs (
    id INTEGER PRIMARY KEY,
    capture_id INTEGER NOT NULL REFERENCES captures (id),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE verdicts (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs (id),
    rule_id TEXT NOT NULL,
    rule_version INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    checked INTEGER NOT NULL,
    failed INTEGER NOT NULL,
    packets TEXT NOT NULL,
    detail TEXT NOT NULL,
    not_evaluated INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE explanations (
    run_id INTEGER NOT NULL REFERENCES runs (id),
    rule_id TEXT NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (run_id, rule_id)
);
CREATE TABLE manual_reviews (
    id INTEGER PRIMARY KEY,
    capture_id INTEGER NOT NULL REFERENCES captures (id),
    seconds INTEGER NOT NULL,
    submitted TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE manual_flags (
    id INTEGER PRIMARY KEY,
    review_id INTEGER NOT NULL REFERENCES manual_reviews (id),
    requirement TEXT NOT NULL,
    packets TEXT NOT NULL,
    note TEXT NOT NULL
);
CREATE TABLE agent_runs (
    id INTEGER PRIMARY KEY,
    capture_id INTEGER NOT NULL REFERENCES captures (id),
    requirement_id TEXT NOT NULL,
    skill_name TEXT NOT NULL,
    skill_version INTEGER NOT NULL,
    model TEXT NOT NULL,
    think INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed', 'stopped')),
    findings TEXT,
    summary TEXT NOT NULL DEFAULT '',
    error TEXT,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished TEXT,
    seconds REAL,
    observer_budget INTEGER NOT NULL DEFAULT 20,
    rounds INTEGER NOT NULL DEFAULT 1,
    critic_model TEXT
);
CREATE TABLE agent_steps (
    run_id INTEGER NOT NULL REFERENCES agent_runs (id),
    step INTEGER NOT NULL,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'controller',
    round INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (run_id, step)
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE VIRTUAL TABLE spec_pages USING fts5(page UNINDEXED, corpus UNINDEXED, text);
CREATE TABLE spec_chunks (
    corpus TEXT NOT NULL,
    chunk_id TEXT NOT NULL,
    page TEXT NOT NULL,
    passage INTEGER NOT NULL,
    start INTEGER NOT NULL,
    end_ INTEGER NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (corpus, chunk_id)
);
CREATE VIRTUAL TABLE chunk_fts USING fts5(corpus UNINDEXED, chunk_id UNINDEXED, text);
