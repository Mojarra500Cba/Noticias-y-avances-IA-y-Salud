-- ==============================================================================
-- Fase 6 (Producción): Paridad exacta entre dominio Python y PostgreSQL 16
-- ==============================================================================

-- 1. Ampliación de stories para borradores, etiquetas EU AI Act y voz humana propia
ALTER TABLE stories
    ADD COLUMN IF NOT EXISTS draft_script TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS social_copy_summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS required_labels_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS blocked_reasons_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS voiceover_json JSONB,
    ADD COLUMN IF NOT EXISTS is_sample BOOLEAN NOT NULL DEFAULT FALSE;

-- 2. Ampliación de publications para Shadow Mode, backoff, costes X API y advertencias
ALTER TABLE publications
    ADD COLUMN IF NOT EXISTS shadow_mode BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS estimated_api_cost_usd NUMERIC(10,4) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS validation_warnings_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS next_retry_backoff_seconds INTEGER;

ALTER TABLE publications DROP CONSTRAINT IF EXISTS publications_status_check;
ALTER TABLE publications
    ADD CONSTRAINT publications_status_check CHECK (status IN (
        'queued',
        'publishing',
        'shadow_published',
        'published',
        'retry_scheduled',
        'failed',
        'dlq',
        'blocked_kill_switch',
        'blocked_policy',
        'retracted'
    ));

-- 3. Columnas de agrupación directa en metric_snapshots (NULL-safe para APIs oficiales)
ALTER TABLE metric_snapshots
    ADD COLUMN IF NOT EXISTS story_id UUID REFERENCES stories(story_id) ON DELETE CASCADE,
    ADD COLUMN IF NOT EXISTS platform TEXT CHECK (
        platform IS NULL OR platform IN ('youtube', 'instagram', 'tiktok', 'facebook', 'x', 'linkedin')
    ),
    ADD COLUMN IF NOT EXISTS domain TEXT CHECK (
        domain IS NULL OR domain IN ('ai_tech', 'medicine_health', 'ai_medicine', 'biomedical_research')
    ),
    ADD COLUMN IF NOT EXISTS format TEXT;

CREATE INDEX IF NOT EXISTS idx_metric_snapshots_domain_format
    ON metric_snapshots (domain, format, platform);
