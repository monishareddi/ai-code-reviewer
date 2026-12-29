CREATE TABLE IF NOT EXISTS installations (
    id BIGINT PRIMARY KEY,
    account TEXT,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS reviews (
    id BIGSERIAL PRIMARY KEY,
    job_key TEXT NOT NULL UNIQUE,
    repo TEXT NOT NULL,
    pr_number INT NOT NULL,
    head_sha TEXT NOT NULL,
    installation_id BIGINT,
    status TEXT NOT NULL,
    attempts INT NOT NULL DEFAULT 1,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    duration_ms INT,
    files_reviewed INT,
    files_skipped INT,
    input_tokens INT,
    output_tokens INT,
    cost_usd NUMERIC(12, 6),
    model TEXT,
    context_chunks INT,
    summary TEXT,
    error TEXT
);

CREATE INDEX IF NOT EXISTS reviews_started_idx ON reviews (started_at DESC);

CREATE TABLE IF NOT EXISTS review_comments (
    id BIGSERIAL PRIMARY KEY,
    review_id BIGINT NOT NULL REFERENCES reviews (id) ON DELETE CASCADE,
    file TEXT NOT NULL,
    line INT NOT NULL,
    severity TEXT NOT NULL,
    message TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS review_comments_review_idx ON review_comments (review_id);

CREATE TABLE IF NOT EXISTS repo_index (
    repo TEXT PRIMARY KEY,
    ref TEXT NOT NULL,
    chunk_count INT NOT NULL,
    indexed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS code_chunks (
    id BIGSERIAL PRIMARY KEY,
    repo TEXT NOT NULL,
    path TEXT NOT NULL,
    start_line INT NOT NULL,
    end_line INT NOT NULL,
    symbol TEXT,
    content TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS code_chunks_symbol_idx ON code_chunks (repo, symbol);
