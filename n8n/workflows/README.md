# Workflows n8n (Versionados en Git)

Convención para exportaciones JSON de n8n Community Edition (`EXECUTIONS_MODE=queue`):

- **Nunca exportar credenciales ni tokens** en los JSON de este directorio.
- Nombrado por etapa: `01_ingest_ai_sources.json`, `02_ingest_medical_sources.json`, `03_trend_intelligence.json`, `04_editorial_verify_gate.json`, `05_content_and_media.json`, `06_publisher_with_kill_switch.json`, `07_analytics_collector.json`, `99_alerts_and_dlq.json`.
- Todos los flujos de publicación deben invocar pre-flight `GET /v1/kill-switch/status` y verificar `publishing_policies` + `idempotency_key`.
- Los workflows reales se añadirán a partir de la Fase 1 y Fase 2.
