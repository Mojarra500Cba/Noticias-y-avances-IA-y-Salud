-- ==============================================================================
-- AI & Medical Newsroom 24/7 — Esquema Inicial PostgreSQL 16 + pgvector
-- ==============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;

-- ------------------------------------------------------------------------------
-- 1. Políticas de publicación y Kill Switch (singleton id = 1)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS publishing_policies (
    id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    -- Fail-safe: toda publicación automática arranca BLOQUEADA
    global_auto_publish_kill_switch BOOLEAN NOT NULL DEFAULT TRUE,
    tech_auto_publish_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    medical_auto_publish_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    min_reliability_hard_block SMALLINT NOT NULL DEFAULT 50 CHECK (min_reliability_hard_block BETWEEN 0 AND 100),
    min_reliability_tech_auto SMALLINT NOT NULL DEFAULT 75 CHECK (min_reliability_tech_auto BETWEEN 50 AND 100),
    min_reliability_medical SMALLINT NOT NULL DEFAULT 70 CHECK (min_reliability_medical BETWEEN 50 AND 100),
    min_viral_threshold SMALLINT NOT NULL DEFAULT 40 CHECK (min_viral_threshold BETWEEN 0 AND 100),
    daily_llm_budget_usd NUMERIC(8,2) NOT NULL DEFAULT 10.00 CHECK (daily_llm_budget_usd >= 0),
    max_daily_posts_per_platform SMALLINT NOT NULL DEFAULT 6 CHECK (max_daily_posts_per_platform >= 0),
    updated_by TEXT NOT NULL DEFAULT 'system_init',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO publishing_policies (id, updated_by)
VALUES (1, 'system_init')
ON CONFLICT (id) DO NOTHING;

-- ------------------------------------------------------------------------------
-- 2. Noticias / Historias editoriales (índices desacoplados + estados)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stories (
    story_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id TEXT NOT NULL,
    domain TEXT NOT NULL CHECK (domain IN (
        'ai_tech',
        'medicine_health',
        'ai_medicine',
        'biomedical_research'
    )),
    -- 3 estados editoriales iniciales + estados operativos de salida
    editorial_state TEXT NOT NULL DEFAULT 'draft_generated' CHECK (editorial_state IN (
        'draft_generated',
        'pending_human_review',
        'approved_for_publish',
        'publishing_locked',
        'published',
        'publish_failed',
        'rejected_editorial',
        'discarded',
        'retracted'
    )),
    title TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    event_date DATE,
    publication_date DATE,
    -- Índices ESTRICTAMENTE SEPARADOS (nunca se promedian)
    viral_potential_score SMALLINT CHECK (viral_potential_score BETWEEN 0 AND 100),
    scientific_reliability_score SMALLINT CHECK (scientific_reliability_score BETWEEN 0 AND 100),
    score_formula_version TEXT NOT NULL DEFAULT 'v1.0',
    risk_level TEXT NOT NULL DEFAULT 'HIGH' CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH')),
    mandatory_human_review BOOLEAN NOT NULL DEFAULT TRUE,
    dedup_hash TEXT NOT NULL,
    embedding VECTOR(1536),
    rejection_reason TEXT,
    approved_by TEXT,
    approved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    -- Hard rule en BD: prohibido aprobar para publicación si la confiabilidad es < 50 o NULL
    CONSTRAINT chk_no_approve_low_reliability CHECK (
        editorial_state NOT IN ('approved_for_publish', 'publishing_locked', 'published')
        OR (scientific_reliability_score IS NOT NULL AND scientific_reliability_score >= 50)
    ),
    -- Hard rule en BD: todo contenido médico/biomédico/IA-salud de riesgo MEDIUM o HIGH exige approved_by
    CONSTRAINT chk_high_risk_medical_human_approval CHECK (
        NOT (
            editorial_state IN ('approved_for_publish', 'publishing_locked', 'published')
            AND domain IN ('medicine_health', 'ai_medicine', 'biomedical_research')
            AND risk_level IN ('MEDIUM', 'HIGH')
        )
        OR (approved_by IS NOT NULL AND length(trim(approved_by)) > 0)
    )
);

CREATE INDEX IF NOT EXISTS idx_stories_state ON stories (editorial_state);
CREATE INDEX IF NOT EXISTS idx_stories_domain_created ON stories (domain, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_stories_dedup_hash ON stories (dedup_hash);
CREATE UNIQUE INDEX IF NOT EXISTS uq_stories_canonical_url ON stories (canonical_url);

-- ------------------------------------------------------------------------------
-- 3. Evidencia científica obligatoria (9 campos del protocolo de rigor)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scientific_evidence (
    evidence_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    story_id UUID NOT NULL REFERENCES stories(story_id) ON DELETE CASCADE,
    primary_source_title TEXT NOT NULL,
    primary_source_publisher TEXT NOT NULL,
    primary_url TEXT NOT NULL,
    primary_http_status SMALLINT,
    content_sha256 TEXT,
    access_type TEXT NOT NULL CHECK (access_type IN (
        'open_access', 'abstract_only', 'regulatory_notice', 'press_release', 'unreachable'
    )),
    doi TEXT,
    doi_verified_crossref BOOLEAN,
    pmid TEXT,
    pmid_verified_pubmed BOOLEAN,
    nct_id TEXT,
    arxiv_id TEXT,
    regulatory_ref TEXT,
    publication_status TEXT NOT NULL CHECK (publication_status IN (
        'peer_reviewed', 'preprint', 'regulatory_alert',
        'clinical_trial_registry', 'corporate_whitepaper', 'retracted'
    )),
    study_type TEXT NOT NULL CHECK (study_type IN (
        'systematic_review_meta_analysis', 'rct', 'cohort', 'case_control',
        'observational', 'diagnostic_ai_validation', 'case_report',
        'animal', 'in_vitro', 'in_silico', 'guideline', 'tech_announcement', 'unknown'
    )),
    methodology_summary TEXT NOT NULL,
    sample_size_n INTEGER CHECK (sample_size_n IS NULL OR sample_size_n >= 0),
    sample_size_note TEXT,
    results_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    coi_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    claims_audit_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    risk_triggers_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    gate_passed BOOLEAN NOT NULL DEFAULT FALSE,
    blocked_reasons_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    verified_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_evidence_story_id ON scientific_evidence (story_id);
CREATE INDEX IF NOT EXISTS idx_evidence_doi ON scientific_evidence (doi) WHERE doi IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_evidence_pmid ON scientific_evidence (pmid) WHERE pmid IS NOT NULL;

-- ------------------------------------------------------------------------------
-- 4. Activos multimedia generados (con trazabilidad EU AI Act Art. 50)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS media_assets (
    asset_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    story_id UUID NOT NULL REFERENCES stories(story_id) ON DELETE CASCADE,
    platform TEXT NOT NULL CHECK (platform IN ('youtube', 'instagram', 'tiktok', 'facebook', 'x', 'linkedin')),
    format TEXT NOT NULL,
    r2_object_key TEXT,
    mime_type TEXT,
    duration_seconds NUMERIC(8,2),
    license_record_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    contains_synthetic_media BOOLEAN NOT NULL DEFAULT TRUE,
    ai_disclosure_label TEXT,
    c2pa_manifest_attached BOOLEAN NOT NULL DEFAULT FALSE,
    sha256_checksum TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ------------------------------------------------------------------------------
-- 5. Publicaciones multiplataforma e idempotencia
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS publications (
    pub_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    story_id UUID NOT NULL REFERENCES stories(story_id),
    asset_id UUID REFERENCES media_assets(asset_id),
    platform TEXT NOT NULL CHECK (platform IN ('youtube', 'instagram', 'tiktok', 'facebook', 'x', 'linkedin')),
    format TEXT NOT NULL,
    idempotency_key TEXT UNIQUE NOT NULL,
    caption_text TEXT NOT NULL,
    source_links_included BOOLEAN NOT NULL DEFAULT FALSE,
    scheduled_at TIMESTAMPTZ,
    published_at TIMESTAMPTZ,
    external_post_id TEXT,
    external_url TEXT,
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN (
        'queued', 'publishing', 'published', 'failed', 'dlq', 'blocked_kill_switch', 'retracted'
    )),
    retry_count SMALLINT NOT NULL DEFAULT 0,
    approved_by TEXT,
    ai_disclosure_applied BOOLEAN NOT NULL DEFAULT TRUE,
    error_detail TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_publications_status_sched ON publications (status, scheduled_at);

-- ------------------------------------------------------------------------------
-- 6. Analítica por publicación (NULL cuando la API oficial no expone la métrica)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS metric_snapshots (
    snapshot_id BIGSERIAL PRIMARY KEY,
    pub_id UUID NOT NULL REFERENCES publications(pub_id) ON DELETE CASCADE,
    snapshot_window TEXT NOT NULL CHECK (snapshot_window IN ('T+1h', 'T+24h', 'T+72h', 'T+7d', 'T+30d', 'manual_csv')),
    reach BIGINT,
    views BIGINT,
    retention_pct NUMERIC(5,2) CHECK (retention_pct IS NULL OR (retention_pct BETWEEN 0 AND 100)),
    avg_watch_seconds NUMERIC(10,2),
    shares BIGINT,
    saves BIGINT,
    comments BIGINT,
    followers_gained INTEGER,
    availability_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (pub_id, snapshot_window)
);

-- ------------------------------------------------------------------------------
-- 7. Registro de costes diarios de IA (protección presupuestaria)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS llm_usage_ledger (
    usage_id BIGSERIAL PRIMARY KEY,
    trace_id UUID NOT NULL,
    agent_name TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    cached_input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd NUMERIC(10,6) NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_llm_usage_created ON llm_usage_ledger (created_at);

-- ------------------------------------------------------------------------------
-- 8. Tokens OAuth cifrados (AES-256-GCM; clave fuera de BD)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS oauth_tokens (
    platform TEXT PRIMARY KEY CHECK (platform IN ('youtube', 'instagram', 'tiktok', 'facebook', 'x', 'linkedin')),
    account_ref TEXT NOT NULL,
    access_token_ciphertext BYTEA NOT NULL,
    refresh_token_ciphertext BYTEA,
    nonce BYTEA NOT NULL,
    scopes TEXT[] NOT NULL DEFAULT '{}',
    expires_at TIMESTAMPTZ,
    rotated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ------------------------------------------------------------------------------
-- 9. Registro de auditoría inmutable (append-only)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_events (
    event_id BIGSERIAL PRIMARY KEY,
    trace_id UUID NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT,
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_trace ON audit_events (trace_id);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_events (created_at DESC);

CREATE OR REPLACE FUNCTION prevent_audit_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'audit_events es inmutable (append-only): operacion % prohibida', TG_OP;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_audit_events_immutable ON audit_events;
CREATE TRIGGER trg_audit_events_immutable
BEFORE UPDATE OR DELETE ON audit_events
FOR EACH ROW EXECUTE FUNCTION prevent_audit_mutation();

-- Trigger genérico de updated_at
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_stories_updated_at ON stories;
CREATE TRIGGER trg_stories_updated_at BEFORE UPDATE ON stories
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_publications_updated_at ON publications;
CREATE TRIGGER trg_publications_updated_at BEFORE UPDATE ON publications
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_policies_updated_at ON publishing_policies;
CREATE TRIGGER trg_policies_updated_at BEFORE UPDATE ON publishing_policies
FOR EACH ROW EXECUTE FUNCTION set_updated_at();
