-- ==============================================================================
-- Fase 1: Estado de polling incremental y candidatos ingeridos (ETag/dedup)
-- ==============================================================================

CREATE TABLE IF NOT EXISTS source_feed_state (
    source_id TEXT PRIMARY KEY,
    etag TEXT,
    last_modified TEXT,
    last_attempt_at TIMESTAMPTZ,
    last_success_at TIMESTAMPTZ,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS raw_candidates (
    candidate_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id TEXT NOT NULL,
    domain TEXT NOT NULL CHECK (domain IN (
        'ai_tech', 'medicine_health', 'ai_medicine', 'biomedical_research'
    )),
    title TEXT NOT NULL,
    canonical_url TEXT NOT NULL,
    dedup_hash TEXT NOT NULL,
    event_date DATE,
    publication_date DATE,
    summary TEXT NOT NULL DEFAULT '',
    identifiers_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    publication_status TEXT NOT NULL DEFAULT 'unknown',
    force_risk_level TEXT CHECK (force_risk_level IS NULL OR force_risk_level IN ('LOW', 'MEDIUM', 'HIGH')),
    can_be_primary_source BOOLEAN NOT NULL DEFAULT TRUE,
    raw_metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    promoted_story_id UUID REFERENCES stories(story_id),
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (dedup_hash)
);

CREATE INDEX IF NOT EXISTS idx_raw_candidates_source_ingested
    ON raw_candidates (source_id, ingested_at DESC);
CREATE INDEX IF NOT EXISTS idx_raw_candidates_unpromoted
    ON raw_candidates (ingested_at DESC) WHERE promoted_story_id IS NULL;

DROP TRIGGER IF EXISTS trg_source_feed_state_updated_at ON source_feed_state;
CREATE TRIGGER trg_source_feed_state_updated_at BEFORE UPDATE ON source_feed_state
FOR EACH ROW EXECUTE FUNCTION set_updated_at();
