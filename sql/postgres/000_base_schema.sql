-- 000: v1 base schema (patients, doctors, links, invites, sessions, reports).
--
-- Only needed on a fresh database. Reconstructed from the queries in
-- src/infrastructure/cloud_sql/cloud_sql_client.py. Run before 001 and 002:
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f sql/postgres/000_base_schema.sql

BEGIN;

CREATE TABLE IF NOT EXISTS patients (
    patient_id  TEXT PRIMARY KEY,               -- Firebase UID
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS doctors (
    doctor_id   TEXT PRIMARY KEY,               -- Firebase UID
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS doctor_patient_link (
    doctor_id   TEXT NOT NULL REFERENCES doctors (doctor_id),
    patient_id  TEXT NOT NULL REFERENCES patients (patient_id),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (doctor_id, patient_id)
);

CREATE TABLE IF NOT EXISTS invite_tokens (
    token       TEXT PRIMARY KEY,
    patient_id  TEXT NOT NULL REFERENCES patients (patient_id),
    expires_at  TIMESTAMPTZ NOT NULL,
    is_used     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- v1 sessions (session_id is "<uid>_<iso timestamp>", not a UUID).
CREATE TABLE IF NOT EXISTS sessions (
    session_id    TEXT PRIMARY KEY,
    patient_id    TEXT REFERENCES patients (patient_id),
    started_at    TIMESTAMPTZ,
    zero_pose_at  TIMESTAMPTZ
);

-- v1 reports. The unique index on session_id is added by 001.
CREATE TABLE IF NOT EXISTS reports (
    id              BIGSERIAL PRIMARY KEY,
    session_id      TEXT NOT NULL,
    duration        DOUBLE PRECISION,
    max_flexion     DOUBLE PRECISION,
    max_extension   DOUBLE PRECISION,
    max_pronation   DOUBLE PRECISION,
    max_supination  DOUBLE PRECISION,
    rep_count       INT,
    pain_level      DOUBLE PRECISION
);

COMMIT;
