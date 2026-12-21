-- =====================================================================
-- Steward schema for PostgreSQL / Supabase
-- Generated from steward.db.models.Base.metadata (SQLAlchemy 2.x)
--
-- Cara pakai:
--   1. Buka Supabase -> SQL Editor -> New query
--   2. Tempel seluruh isi file ini
--   3. Klik Run
--
-- Jalankan sekali pada database kosong. File ini tidak memakai
-- "IF NOT EXISTS", sama seperti Base.metadata.create_all.
-- Untuk database yang sudah ada: aplikasi otomatis menambahkan kolom/index
-- yang hilang saat start (hanya additive, tidak menghapus data). Perubahan
-- destruktif tetap lewat Alembic.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1. TABEL (persis sesuai model SQLAlchemy)
-- ---------------------------------------------------------------------

CREATE TABLE agent_runs (
    run_id        VARCHAR(80)  NOT NULL,
    file          VARCHAR(300) NOT NULL,
    message_id    VARCHAR(400) NOT NULL,
    outcome       VARCHAR(40)  NOT NULL,
    reason        TEXT         NOT NULL,
    llm           VARCHAR(60)  NOT NULL,
    model         VARCHAR(120) NOT NULL,
    steps         INTEGER      NOT NULL,
    input_tokens  INTEGER      NOT NULL,
    output_tokens INTEGER      NOT NULL,
    cost_usd      FLOAT        NOT NULL,
    flags         JSON         NOT NULL,
    status        VARCHAR(30)  NOT NULL,
    error         TEXT,
    trace         JSON,
    trace_sha256  VARCHAR(64),
    started_at    TIMESTAMP WITH TIME ZONE NOT NULL,
    finished_at   TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (run_id)
);
CREATE INDEX ix_agent_runs_outcome    ON agent_runs (outcome);
CREATE INDEX ix_agent_runs_started_at ON agent_runs (started_at);
CREATE INDEX ix_agent_runs_status     ON agent_runs (status);

CREATE TABLE agent_settings (
    key        VARCHAR(80)  NOT NULL,
    value      JSON         NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_by VARCHAR(200) NOT NULL,
    PRIMARY KEY (key)
);

CREATE TABLE audit_events (
    seq    SERIAL      NOT NULL,
    ts     VARCHAR(40) NOT NULL,
    run_id VARCHAR(80) NOT NULL,
    type   VARCHAR(40) NOT NULL,
    data   JSON        NOT NULL,
    prev   VARCHAR(64) NOT NULL,
    hash   VARCHAR(64) NOT NULL,
    PRIMARY KEY (seq)
);
CREATE INDEX ix_audit_events_run_id  ON audit_events (run_id);
CREATE INDEX ix_audit_events_run_seq ON audit_events (run_id, seq);
CREATE INDEX ix_audit_events_ts     ON audit_events (ts);
CREATE INDEX ix_audit_events_type   ON audit_events (type);

CREATE TABLE audit_state (
    id        INTEGER     NOT NULL,
    last_seq  INTEGER     NOT NULL,
    last_hash VARCHAR(64) NOT NULL,
    PRIMARY KEY (id)
);

CREATE TABLE calendar_events (
    id         VARCHAR(64)  NOT NULL,
    uid        VARCHAR(200) NOT NULL,
    summary    VARCHAR(300) NOT NULL,
    status     VARCHAR(30)  NOT NULL,
    start_at   TIMESTAMP WITH TIME ZONE NOT NULL,
    end_at     TIMESTAMP WITH TIME ZONE NOT NULL,
    rrule      VARCHAR(500),
    exdates    JSON         NOT NULL,
    rdates     JSON         NOT NULL,
    source     VARCHAR(30)  NOT NULL,
    run_id     VARCHAR(80),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (uid)
);
CREATE INDEX ix_calendar_events_end_at   ON calendar_events (end_at);
CREATE INDEX ix_calendar_events_start_at ON calendar_events (start_at);

CREATE TABLE contacts (
    id         VARCHAR(64)  NOT NULL,
    name       VARCHAR(200) NOT NULL,
    email      VARCHAR(300) NOT NULL,
    title      VARCHAR(200) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id)
);
CREATE UNIQUE INDEX ix_contacts_email ON contacts (email);

CREATE TABLE inbound_messages (
    id                VARCHAR(64)  NOT NULL,
    message_id        VARCHAR(400) NOT NULL,
    filename          VARCHAR(300) NOT NULL,
    from_name         VARCHAR(200) NOT NULL,
    from_addr         VARCHAR(300) NOT NULL,
    subject           VARCHAR(300) NOT NULL,
    received_at       TIMESTAMP WITH TIME ZONE NOT NULL,
    visible_text      TEXT         NOT NULL,
    hidden            JSON         NOT NULL,
    injection_phrases JSON         NOT NULL,
    raw_email_b64     TEXT         NOT NULL,
    status            VARCHAR(30)  NOT NULL,
    outcome           VARCHAR(40)  NOT NULL,
    reason            TEXT         NOT NULL,
    run_id            VARCHAR(80),
    flags             JSON         NOT NULL,
    blob_url          TEXT,
    created_at        TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at        TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (message_id)
);
CREATE INDEX ix_inbound_messages_status ON inbound_messages (status);

CREATE TABLE kill_switch_state (
    id         INTEGER      NOT NULL,
    active     BOOLEAN      NOT NULL,
    reason     VARCHAR(300) NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_by VARCHAR(200) NOT NULL,
    PRIMARY KEY (id)
);

CREATE TABLE notes (
    id         VARCHAR(64)  NOT NULL,
    run_id     VARCHAR(80)  NOT NULL,
    kind       VARCHAR(30)  NOT NULL,
    title      VARCHAR(300) NOT NULL,
    body       TEXT         NOT NULL,
    day        VARCHAR(20)  NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id)
);
CREATE INDEX ix_notes_run_id ON notes (run_id);

CREATE TABLE outbox_messages (
    id          VARCHAR(64)  NOT NULL,
    run_id      VARCHAR(80)  NOT NULL,
    kind        VARCHAR(30)  NOT NULL,
    to_addr     VARCHAR(300) NOT NULL,
    subject     VARCHAR(300) NOT NULL,
    body        TEXT         NOT NULL,
    in_reply_to VARCHAR(400) NOT NULL,
    raw_eml     TEXT         NOT NULL,
    blob_url    TEXT,
    created_at  TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id)
);
CREATE INDEX ix_outbox_messages_run_id ON outbox_messages (run_id);

CREATE TABLE processed_messages (
    message_id   VARCHAR(400) NOT NULL,
    outcome      VARCHAR(40)  NOT NULL,
    run_id       VARCHAR(80)  NOT NULL,
    claimed_at   TIMESTAMP WITH TIME ZONE,
    processed_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (message_id)
);

CREATE TABLE queue_jobs (
    id              VARCHAR(64)  NOT NULL,
    type            VARCHAR(60)  NOT NULL,
    payload         JSON         NOT NULL,
    idempotency_key VARCHAR(300),
    status          VARCHAR(20)  NOT NULL,
    attempts        INTEGER      NOT NULL,
    max_attempts    INTEGER      NOT NULL,
    run_after       TIMESTAMP WITH TIME ZONE NOT NULL,
    last_error      TEXT,
    result          JSON,
    published_at    TIMESTAMP WITH TIME ZONE,
    remote_id       VARCHAR(200),
    created_at      TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at      TIMESTAMP WITH TIME ZONE NOT NULL,
    started_at      TIMESTAMP WITH TIME ZONE,
    finished_at     TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    UNIQUE (idempotency_key)
);
CREATE INDEX ix_queue_jobs_run_after        ON queue_jobs (run_after);
CREATE INDEX ix_queue_jobs_status           ON queue_jobs (status);
CREATE INDEX ix_queue_jobs_status_run_after ON queue_jobs (status, run_after);
CREATE INDEX ix_queue_jobs_type             ON queue_jobs (type);

CREATE TABLE review_items (
    id                 VARCHAR(64)  NOT NULL,
    run_id             VARCHAR(80)  NOT NULL,
    message_id         VARCHAR(400) NOT NULL,
    file               VARCHAR(300) NOT NULL,
    reason             TEXT         NOT NULL,
    flags              JSON         NOT NULL,
    raw_email_b64      TEXT         NOT NULL,
    status             VARCHAR(30)  NOT NULL,
    created_at         TIMESTAMP WITH TIME ZONE NOT NULL,
    reviewed_at        TIMESTAMP WITH TIME ZONE,
    reviewed_by        VARCHAR(200),
    note               TEXT         NOT NULL,
    resolution_run_id  VARCHAR(80),
    resolution_outcome VARCHAR(40)  NOT NULL,
    blob_url           TEXT,
    draft              JSON,
    PRIMARY KEY (id)
);
CREATE INDEX ix_review_items_run_id ON review_items (run_id);
CREATE INDEX ix_review_items_status ON review_items (status);

CREATE TABLE review_actions (
    id         VARCHAR(64)  NOT NULL,
    review_id  VARCHAR(64)  NOT NULL,
    action     VARCHAR(30)  NOT NULL,
    actor      VARCHAR(200) NOT NULL,
    note       TEXT         NOT NULL,
    payload    JSON         NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY (review_id) REFERENCES review_items (id) ON DELETE CASCADE
);
CREATE INDEX ix_review_actions_review_id      ON review_actions (review_id);
CREATE INDEX ix_review_actions_review_created ON review_actions (review_id, created_at);

CREATE TABLE oauth_credentials (
    id                      VARCHAR(64)  NOT NULL,
    provider                VARCHAR(40)  NOT NULL,
    account_email           VARCHAR(300) NOT NULL,
    encrypted_access_token  TEXT         NOT NULL,
    encrypted_refresh_token TEXT         NOT NULL,
    expires_at              TIMESTAMP WITH TIME ZONE,
    scopes                  VARCHAR(1000) NOT NULL,
    status                  VARCHAR(20)  NOT NULL,
    last_error              VARCHAR(500) NOT NULL,
    connected_by            VARCHAR(200) NOT NULL,
    created_at              TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at              TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_oauth_provider_account UNIQUE (provider, account_email)
);
CREATE INDEX ix_oauth_credentials_provider        ON oauth_credentials (provider);
CREATE INDEX ix_oauth_credentials_provider_status ON oauth_credentials (provider, status);

CREATE TABLE throttle_buckets (
    key          VARCHAR(400) NOT NULL,
    kind         VARCHAR(40)  NOT NULL,
    window_start TIMESTAMP WITH TIME ZONE NOT NULL,
    count        INTEGER      NOT NULL,
    locked_until TIMESTAMP WITH TIME ZONE,
    updated_at   TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (key, kind)
);
CREATE INDEX ix_throttle_buckets_locked_until ON throttle_buckets (locked_until);

CREATE TABLE users (
    id            VARCHAR(64)  NOT NULL,
    email         VARCHAR(300) NOT NULL,
    name          VARCHAR(200) NOT NULL,
    password_hash VARCHAR(300) NOT NULL,
    role          VARCHAR(20)  NOT NULL,
    active        BOOLEAN      NOT NULL,
    created_at    TIMESTAMP WITH TIME ZONE NOT NULL,
    last_login_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id)
);
CREATE UNIQUE INDEX ix_users_email ON users (email);

-- ---------------------------------------------------------------------
-- 2. DATA STATIS WAJIB (singleton row, sama seperti init_schema)
-- ---------------------------------------------------------------------

INSERT INTO audit_state (id, last_seq, last_hash)
VALUES (1, 0, repeat('0', 64))
ON CONFLICT (id) DO NOTHING;

INSERT INTO kill_switch_state (id, active, reason, updated_at, updated_by)
VALUES (1, false, '', now(), 'system')
ON CONFLICT (id) DO NOTHING;

-- ---------------------------------------------------------------------
-- 3. OPSIONAL: default di sisi server
--    Model SQLAlchemy memakai default di Python, jadi create_all tidak
--    membuat DEFAULT. Bagian ini menyalinnya ke database supaya insert
--    lewat dashboard/PostgREST tetap aman. Boleh dihapus.
-- ---------------------------------------------------------------------

ALTER TABLE agent_runs
  ALTER COLUMN file SET DEFAULT '', ALTER COLUMN message_id SET DEFAULT '',
  ALTER COLUMN outcome SET DEFAULT 'running', ALTER COLUMN reason SET DEFAULT '',
  ALTER COLUMN llm SET DEFAULT '', ALTER COLUMN model SET DEFAULT '',
  ALTER COLUMN steps SET DEFAULT 0, ALTER COLUMN input_tokens SET DEFAULT 0,
  ALTER COLUMN output_tokens SET DEFAULT 0, ALTER COLUMN cost_usd SET DEFAULT 0,
  ALTER COLUMN flags SET DEFAULT '[]'::json, ALTER COLUMN status SET DEFAULT 'running',
  ALTER COLUMN started_at SET DEFAULT now();

ALTER TABLE agent_settings
  ALTER COLUMN updated_at SET DEFAULT now(), ALTER COLUMN updated_by SET DEFAULT 'system';

ALTER TABLE audit_events ALTER COLUMN data SET DEFAULT '{}'::json;

ALTER TABLE audit_state
  ALTER COLUMN id SET DEFAULT 1, ALTER COLUMN last_seq SET DEFAULT 0,
  ALTER COLUMN last_hash SET DEFAULT repeat('0', 64);

ALTER TABLE calendar_events
  ALTER COLUMN summary SET DEFAULT '', ALTER COLUMN status SET DEFAULT 'TENTATIVE',
  ALTER COLUMN exdates SET DEFAULT '[]'::json, ALTER COLUMN rdates SET DEFAULT '[]'::json,
  ALTER COLUMN source SET DEFAULT 'agent', ALTER COLUMN created_at SET DEFAULT now();

ALTER TABLE contacts
  ALTER COLUMN title SET DEFAULT '', ALTER COLUMN created_at SET DEFAULT now();

ALTER TABLE inbound_messages
  ALTER COLUMN filename SET DEFAULT 'message.eml', ALTER COLUMN from_name SET DEFAULT '',
  ALTER COLUMN from_addr SET DEFAULT '', ALTER COLUMN subject SET DEFAULT '',
  ALTER COLUMN received_at SET DEFAULT now(), ALTER COLUMN visible_text SET DEFAULT '',
  ALTER COLUMN hidden SET DEFAULT '[]'::json,
  ALTER COLUMN injection_phrases SET DEFAULT '[]'::json,
  ALTER COLUMN raw_email_b64 SET DEFAULT '', ALTER COLUMN status SET DEFAULT 'queued',
  ALTER COLUMN outcome SET DEFAULT '', ALTER COLUMN reason SET DEFAULT '',
  ALTER COLUMN flags SET DEFAULT '[]'::json,
  ALTER COLUMN created_at SET DEFAULT now(), ALTER COLUMN updated_at SET DEFAULT now();

ALTER TABLE kill_switch_state
  ALTER COLUMN id SET DEFAULT 1, ALTER COLUMN active SET DEFAULT false,
  ALTER COLUMN reason SET DEFAULT '', ALTER COLUMN updated_at SET DEFAULT now(),
  ALTER COLUMN updated_by SET DEFAULT 'system';

ALTER TABLE notes
  ALTER COLUMN kind SET DEFAULT 'followup', ALTER COLUMN title SET DEFAULT '',
  ALTER COLUMN body SET DEFAULT '', ALTER COLUMN day SET DEFAULT '',
  ALTER COLUMN created_at SET DEFAULT now();

ALTER TABLE processed_messages ALTER COLUMN run_id SET DEFAULT '';

ALTER TABLE queue_jobs
  ALTER COLUMN payload SET DEFAULT '{}'::json, ALTER COLUMN status SET DEFAULT 'pending',
  ALTER COLUMN attempts SET DEFAULT 0, ALTER COLUMN max_attempts SET DEFAULT 5,
  ALTER COLUMN run_after SET DEFAULT now(),
  ALTER COLUMN created_at SET DEFAULT now(), ALTER COLUMN updated_at SET DEFAULT now();

ALTER TABLE review_items
  ALTER COLUMN message_id SET DEFAULT '', ALTER COLUMN file SET DEFAULT '',
  ALTER COLUMN reason SET DEFAULT '', ALTER COLUMN flags SET DEFAULT '[]'::json,
  ALTER COLUMN raw_email_b64 SET DEFAULT '', ALTER COLUMN status SET DEFAULT 'pending',
  ALTER COLUMN created_at SET DEFAULT now(), ALTER COLUMN note SET DEFAULT '',
  ALTER COLUMN resolution_outcome SET DEFAULT '';

ALTER TABLE users
  ALTER COLUMN name SET DEFAULT '', ALTER COLUMN role SET DEFAULT 'operator',
  ALTER COLUMN active SET DEFAULT true, ALTER COLUMN created_at SET DEFAULT now();

-- ---------------------------------------------------------------------
-- 4. OPSIONAL: keamanan Supabase
--    Backend connect sebagai role "postgres" (bypass RLS), sedangkan
--    anon/authenticated tidak boleh membaca tabel ini lewat PostgREST.
--    Hapus tanda komentar kalau kamu tidak memakai anon key untuk tabel
--    Steward.
-- ---------------------------------------------------------------------

-- ALTER TABLE agent_runs          ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE agent_settings      ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE audit_events        ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE audit_state         ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE calendar_events     ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE contacts            ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE inbound_messages    ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE kill_switch_state   ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE notes               ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE outbox_messages     ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE processed_messages  ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE queue_jobs          ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE review_items        ENABLE ROW LEVEL SECURITY;
-- ALTER TABLE users               ENABLE ROW LEVEL SECURITY;

-- =====================================================================
-- Selesai. Setelah ini set DATABASE_URL ke connection string Supabase
-- dan jalankan aplikasi. Tabel dibuat otomatis jika belum ada.
-- =====================================================================
