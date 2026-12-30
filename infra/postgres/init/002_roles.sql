-- ==============================================================================
-- Aislamiento de roles (ejecutar después de crear contraseñas vía entorno)
-- Garantiza que el Performance Analyst NO pueda modificar umbrales ni políticas
-- ==============================================================================

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'newsroom_analyst_ro') THEN
        CREATE ROLE newsroom_analyst_ro NOLOGIN;
    END IF;
END $$;

GRANT SELECT ON stories, scientific_evidence, media_assets, publications, metric_snapshots, llm_usage_ledger TO newsroom_analyst_ro;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON publishing_policies, scientific_evidence, audit_events FROM newsroom_analyst_ro;
