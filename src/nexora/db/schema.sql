-- Nexora assistant schema (idempotent). Applied by `python -m nexora.ingest.cli schema`.
CREATE EXTENSION IF NOT EXISTS vector;

-- ------------------------------------------------------------------ app: users, sessions, memory
CREATE TABLE IF NOT EXISTS users (
    user_id       text PRIMARY KEY,
    username      text UNIQUE NOT NULL,
    password_hash text NOT NULL,
    display_name  text NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id    uuid PRIMARY KEY,
    user_id       text NOT NULL REFERENCES users(user_id),
    title         text NOT NULL DEFAULT 'New conversation',
    summary       text NOT NULL DEFAULT '',
    summary_upto  integer NOT NULL DEFAULT 0,   -- last turn number folded into `summary`
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS sessions_user_idx ON sessions (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    message_id  bigserial PRIMARY KEY,
    session_id  uuid NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    turn        integer NOT NULL,
    role        text NOT NULL CHECK (role IN ('user', 'assistant', 'event')),
    content     text NOT NULL,
    meta        jsonb NOT NULL DEFAULT '{}'::jsonb,   -- tool trace, citations, warnings
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_session_idx ON messages (session_id, message_id);

-- Citations the agent may use in a session: every doc section / tool result it actually saw.
CREATE TABLE IF NOT EXISTS evidence (
    session_id  uuid NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    citation    text NOT NULL,
    turn        integer NOT NULL,
    label       text NOT NULL DEFAULT '',
    PRIMARY KEY (session_id, citation)
);

CREATE TABLE IF NOT EXISTS user_memories (
    memory_id          bigserial PRIMARY KEY,
    user_id            text NOT NULL REFERENCES users(user_id),
    kind               text NOT NULL CHECK (kind IN ('profile', 'preference', 'fact')),
    content            text NOT NULL,
    embedding          vector(384) NOT NULL,
    source_session_id  uuid,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS user_memories_user_idx ON user_memories (user_id);

CREATE TABLE IF NOT EXISTS pending_actions (
    action_id   uuid PRIMARY KEY,
    user_id     text NOT NULL REFERENCES users(user_id),
    session_id  uuid NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    tool        text NOT NULL,
    args        jsonb NOT NULL,
    status      text NOT NULL DEFAULT 'pending',
    result      jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    decided_at  timestamptz
);
ALTER TABLE pending_actions DROP CONSTRAINT IF EXISTS pending_actions_status_check;
ALTER TABLE pending_actions ADD CONSTRAINT pending_actions_status_check
    CHECK (status IN ('pending', 'executing', 'confirmed', 'cancelled', 'failed'));

-- ------------------------------------------------------------------ RAG
CREATE TABLE IF NOT EXISTS doc_chunks (
    chunk_id         text PRIMARY KEY,
    doc_path         text NOT NULL,
    title            text NOT NULL,
    category         text NOT NULL,
    section          text NOT NULL,
    position         integer NOT NULL,
    content          text NOT NULL,
    entity_ids       text[] NOT NULL DEFAULT '{}',
    injection_flags  text[] NOT NULL DEFAULT '{}',
    content_hash     text NOT NULL,
    embedding        vector(384) NOT NULL
);
CREATE INDEX IF NOT EXISTS doc_chunks_entities_idx ON doc_chunks USING gin (entity_ids);

-- ------------------------------------------------------------------ "external systems" (synthetic seed)
CREATE TABLE IF NOT EXISTS employees (
    employee_id text PRIMARY KEY,
    name        text NOT NULL,
    title       text NOT NULL,
    team_id     text NOT NULL,
    email       text NOT NULL,
    location    text NOT NULL
);

CREATE TABLE IF NOT EXISTS oncall_rotations (
    rotation_id            text PRIMARY KEY,
    team_id                text NOT NULL,
    primary_employee_id    text NOT NULL REFERENCES employees(employee_id),
    secondary_employee_id  text NOT NULL REFERENCES employees(employee_id),
    shift_start            timestamptz NOT NULL,
    shift_end              timestamptz NOT NULL,
    pager                  text NOT NULL
);

CREATE SEQUENCE IF NOT EXISTS ticket_seq START 1029;
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id    text PRIMARY KEY,
    title        text NOT NULL,
    description  text NOT NULL,
    status       text NOT NULL CHECK (status IN ('open', 'in_progress', 'blocked', 'done')),
    priority     text NOT NULL CHECK (priority IN ('P1', 'P2', 'P3', 'P4')),
    type         text NOT NULL,
    service_ids  text[] NOT NULL DEFAULT '{}',
    incident_id  text,
    project_id   text,
    team_id      text NOT NULL,
    assignee_id  text REFERENCES employees(employee_id),
    reporter_id  text,
    created_by_user text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS tickets_services_idx ON tickets USING gin (service_ids);

CREATE TABLE IF NOT EXISTS ticket_comments (
    comment_id  bigserial PRIMARY KEY,
    ticket_id   text NOT NULL REFERENCES tickets(ticket_id) ON DELETE CASCADE,
    author      text NOT NULL,
    body        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS clusters (
    cluster_id   text PRIMARY KEY,
    service_id   text NOT NULL,
    region       text NOT NULL,
    environment  text NOT NULL,
    node_count   integer NOT NULL,
    status       text NOT NULL
);

CREATE TABLE IF NOT EXISTS deployments (
    deployment_id        text PRIMARY KEY,
    service_id           text NOT NULL,
    cluster_id           text NOT NULL REFERENCES clusters(cluster_id),
    version              text NOT NULL,
    change_summary       text NOT NULL,
    deployed_at          timestamptz NOT NULL,
    deployed_by          text NOT NULL,
    status               text NOT NULL,
    related_incident_id  text
);

CREATE TABLE IF NOT EXISTS certificates (
    cert_id                text PRIMARY KEY,
    cluster_id             text NOT NULL REFERENCES clusters(cluster_id),
    service_id             text NOT NULL,
    common_name            text NOT NULL,
    issuer                 text NOT NULL,
    not_before             timestamptz NOT NULL,
    not_after              timestamptz NOT NULL,
    auto_rotation_enabled  boolean NOT NULL,
    chain_valid            boolean NOT NULL,
    last_rotated_at        timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS service_health (
    service_id        text PRIMARY KEY,
    status            text NOT NULL,
    availability_30d  numeric NOT NULL,
    p95_latency_ms    integer NOT NULL,
    error_rate_pct    numeric NOT NULL,
    checked_at        timestamptz NOT NULL
);
