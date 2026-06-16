-- ============================================================
-- BIOPSY REGISTRY — COMPLETE SCHEMA
-- Migration 001 — Initial setup
-- ============================================================

-- pgcrypto gives us gen_random_uuid()
-- Why UUIDs? Sequential IDs (1,2,3) are guessable in URLs.
-- /cases/42 lets an attacker try /cases/41 and /cases/43.
-- UUIDs are random 128-bit values — not guessable.
CREATE EXTENSION IF NOT EXISTS pgcrypto;


-- ============================================================
-- HOSPITALS
-- The tenant root. Every other table links back to this.
-- ============================================================
CREATE TABLE hospitals (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name        VARCHAR(255) NOT NULL UNIQUE,
    code        VARCHAR(10)  NOT NULL UNIQUE,
    city        VARCHAR(100),
    state       VARCHAR(100),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    is_active   BOOLEAN      NOT NULL DEFAULT TRUE
);


-- ============================================================
-- USERS
-- Staff, doctors, admins. Each belongs to one hospital.
-- ============================================================
CREATE TABLE users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id     UUID NOT NULL REFERENCES hospitals(id),
    email           VARCHAR(255) NOT NULL UNIQUE,
    password_hash   VARCHAR(255) NOT NULL,
    full_name       VARCHAR(255) NOT NULL,
    role            VARCHAR(20)  NOT NULL CHECK (role IN ('admin','doctor','staff')),
    designation     VARCHAR(100),
    initials        VARCHAR(5),
    is_active       BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    last_login      TIMESTAMPTZ
);


-- ============================================================
-- PATIENTS
-- Core identity record. Exists independently of any biopsy.
-- One patient can have multiple biopsy cases over time.
-- ============================================================
CREATE TABLE patients (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id     UUID NOT NULL REFERENCES hospitals(id),
    first_name      VARCHAR(100) NOT NULL,
    last_name       VARCHAR(100) NOT NULL,
    date_of_birth   DATE         NOT NULL,
    gender          VARCHAR(20)  CHECK (gender IN ('male','female','other','prefer_not_to_say')),
    phone           VARCHAR(20),
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    created_by      UUID         NOT NULL REFERENCES users(id)
);


-- ============================================================
-- BIOPSY CASES
-- One row per biopsy event.
-- Complex subsections stored as JSONB — explained below.
-- ============================================================
CREATE TABLE biopsy_cases (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id             UUID NOT NULL REFERENCES hospitals(id),
    patient_id              UUID NOT NULL REFERENCES patients(id),
    created_by              UUID NOT NULL REFERENCES users(id),
    nephrologist_id         UUID REFERENCES users(id),

    -- Identity
    case_number             VARCHAR(20) NOT NULL UNIQUE,
    data_entry_date         DATE NOT NULL DEFAULT CURRENT_DATE,

    -- Presentation
    presentation_date       DATE,
    native_or_allograft     VARCHAR(20) CHECK (native_or_allograft IN ('native','allograft')),
    indication              VARCHAR(50) CHECK (indication IN (
                                'nephrotic_syndrome','glomerulonephritis',
                                'rpgn','aki','paraproteinemia','allograft_dysfunction'
                            )),

    -- JSONB sections
    -- Why JSONB for these sections?
    -- The CRF has 80+ fields across symptoms, labs, histology etc.
    -- Putting every field as a column creates an unmaintainable
    -- 80-column table. JSONB lets us store structured data flexibly
    -- while still being queryable: WHERE labs->>'hiv' = 'Pos'
    -- Each section maps directly to a section in the paper CRF.

    symptoms                JSONB DEFAULT '{}',
    comorbidities           JSONB DEFAULT '{}',
    medications             JSONB DEFAULT '{}',
    examination             JSONB DEFAULT '{}',
    labs                    JSONB DEFAULT '{}',
    serology                JSONB DEFAULT '{}',
    clinical_impression_pre TEXT,
    histology               JSONB DEFAULT '{}',
    immunofluorescence      JSONB DEFAULT '{}',
    electron_microscopy     TEXT,
    clinician_commentary    TEXT,
    treatment               JSONB DEFAULT '{}',

    -- Status tracks whether data entry is complete
    -- 'draft' = partially filled, 'complete' = all sections done
    status                  VARCHAR(20) NOT NULL DEFAULT 'draft'
                            CHECK (status IN ('draft','complete')),

    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- ============================================================
-- BIOPSY FOLLOW-UPS
-- One row per time point per case. Max 4 rows per biopsy case.
-- Why a separate table instead of columns on biopsy_cases?
-- Because repeating 15 columns four times = 60 extra columns.
-- With a separate table you query all 3-month outcomes across
-- all hospitals with one WHERE time_point = '3m' clause.
-- ============================================================
CREATE TABLE biopsy_followups (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    biopsy_case_id      UUID NOT NULL REFERENCES biopsy_cases(id),
    hospital_id         UUID NOT NULL REFERENCES hospitals(id),

    time_point          VARCHAR(5) NOT NULL
                        CHECK (time_point IN ('1m','3m','6m','12m')),

    -- Status is computed, not manually entered.
    -- The application calculates this from due_date vs today.
    -- Doctors never set this themselves.
    status              VARCHAR(20) NOT NULL DEFAULT 'pending'
                        CHECK (status IN (
                            'pending',       -- not yet due
                            'due_soon',      -- due within 14 days
                            'overdue',       -- past due, no data entered
                            'available',     -- data entered
                            'unavailable'    -- patient lost to follow-up
                        )),

    due_date            DATE,
    entered_at          TIMESTAMPTZ,
    entered_by          UUID REFERENCES users(id),

    -- Clinical data — only populated when status = 'available'
    dialysis_dependent  BOOLEAN,
    serum_creatinine    NUMERIC(6,2),
    urine_output        NUMERIC(8,2),
    serum_proteins      NUMERIC(5,2),
    urine_routine       JSONB DEFAULT '{}',
    proteinuria         JSONB DEFAULT '{}',
    recovery_status     VARCHAR(30) CHECK (recovery_status IN (
                            'no_recovery','partial_recovery','complete_recovery'
                        )),
    remission_status    VARCHAR(20) CHECK (remission_status IN (
                            'cr','pr','no_remission'
                        )),
    further_therapy     TEXT,
    clinical_impression TEXT,

    -- This constraint ensures you can never accidentally create
    -- two 3-month follow-ups for the same case
    UNIQUE(biopsy_case_id, time_point)
);


-- ============================================================
-- AUDIT LOGS
-- Immutable record of every significant action.
-- The app role cannot UPDATE or DELETE these rows.
-- ============================================================
CREATE TABLE audit_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id     UUID NOT NULL REFERENCES hospitals(id),
    user_id         UUID REFERENCES users(id),
    action          VARCHAR(50) NOT NULL,
    resource_type   VARCHAR(50),
    resource_id     UUID,
    ip_address      INET,
    status          VARCHAR(20) NOT NULL DEFAULT 'success',
    details         JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- ============================================================
-- ROW LEVEL SECURITY
-- This is the core security feature of the entire system.
--
-- How it works:
-- 1. When a user logs in, Flask stores their hospital_id in session
-- 2. Before every DB query, middleware runs:
--    SET app.current_hospital_id = '<uuid>'
-- 3. These policies read that variable and filter EVERY query
-- 4. Even if application code forgets a WHERE clause,
--    the database silently enforces tenant isolation
-- ============================================================

-- Step 1: Enable RLS on every tenant-scoped table
ALTER TABLE patients            ENABLE ROW LEVEL SECURITY;
ALTER TABLE biopsy_cases        ENABLE ROW LEVEL SECURITY;
ALTER TABLE biopsy_followups    ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs          ENABLE ROW LEVEL SECURITY;
ALTER TABLE users               ENABLE ROW LEVEL SECURITY;

-- Step 2: FORCE RLS applies it even to the table owner.
-- Without FORCE, the postgres superuser and table owner
-- bypass RLS entirely. FORCE closes that gap.
ALTER TABLE patients            FORCE ROW LEVEL SECURITY;
ALTER TABLE biopsy_cases        FORCE ROW LEVEL SECURITY;
ALTER TABLE biopsy_followups    FORCE ROW LEVEL SECURITY;
ALTER TABLE audit_logs          FORCE ROW LEVEL SECURITY;
ALTER TABLE users               FORCE ROW LEVEL SECURITY;

-- Step 3: Create the policies
-- USING clause applies to SELECT, UPDATE, DELETE
-- current_setting reads the session variable set by middleware
-- TRUE as second argument means return NULL if not set
-- (instead of raising an error for unauthenticated requests)
-- ::UUID casts the text value to UUID for comparison

CREATE POLICY tenant_isolation ON patients
    USING (hospital_id = current_setting('app.current_hospital_id', TRUE)::UUID);

CREATE POLICY tenant_isolation ON biopsy_cases
    USING (hospital_id = current_setting('app.current_hospital_id', TRUE)::UUID);

CREATE POLICY tenant_isolation ON biopsy_followups
    USING (hospital_id = current_setting('app.current_hospital_id', TRUE)::UUID);

CREATE POLICY tenant_isolation ON audit_logs
    USING (hospital_id = current_setting('app.current_hospital_id', TRUE)::UUID);

CREATE POLICY tenant_isolation ON users
    USING (hospital_id = current_setting('app.current_hospital_id', TRUE)::UUID);


-- ============================================================
-- APP ROLE PERMISSIONS
-- hospital_app is the user Flask connects as.
-- It is NOT a superuser — it cannot bypass RLS.
-- We explicitly revoke UPDATE and DELETE on audit_logs
-- so the application literally cannot tamper with audit records.
-- ============================================================
GRANT USAGE ON SCHEMA public TO hospital_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO hospital_app;
REVOKE UPDATE, DELETE ON audit_logs FROM hospital_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO hospital_app;


-- ============================================================
-- INDEXES
-- Always index: foreign keys, columns in WHERE clauses,
-- columns you sort or filter on frequently.
-- Without indexes PostgreSQL does full table scans.
-- ============================================================
CREATE INDEX idx_patients_hospital         ON patients(hospital_id);
CREATE INDEX idx_biopsy_cases_hospital     ON biopsy_cases(hospital_id);
CREATE INDEX idx_biopsy_cases_patient      ON biopsy_cases(patient_id);
CREATE INDEX idx_biopsy_cases_status       ON biopsy_cases(status);
CREATE INDEX idx_followups_case            ON biopsy_followups(biopsy_case_id);
CREATE INDEX idx_followups_status          ON biopsy_followups(status);
CREATE INDEX idx_followups_due_date        ON biopsy_followups(due_date);
CREATE INDEX idx_audit_hospital            ON audit_logs(hospital_id);
CREATE INDEX idx_audit_created_at          ON audit_logs(created_at);
CREATE INDEX idx_users_hospital            ON users(hospital_id);
CREATE INDEX idx_users_email               ON users(email);


-- ============================================================
-- UPDATED_AT TRIGGER
-- Automatically sets updated_at on every UPDATE to biopsy_cases.
-- You never have to remember to set this in application code.
-- ============================================================
CREATE OR REPLACE FUNCTION update_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER biopsy_cases_updated_at
    BEFORE UPDATE ON biopsy_cases
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
    