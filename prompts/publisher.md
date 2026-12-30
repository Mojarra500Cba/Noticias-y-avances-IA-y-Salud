# Publisher (v1.0 — Ejecución determinista, SIN LLM)

Módulo determinista encargado de programar, distribuir y verificar publicaciones en redes oficiales.

## Pre-flight obligatorio e inviolable
1. `KillSwitchGuard.check().active == False` (verificado en Redis **y** PostgreSQL; *fail-closed* si alguno falla).
2. `editorial_state == approved_for_publish` y permisos de vertical habilitados (o `approved_by` humano registrado para médico riesgo medio/alto).
3. `idempotency_key` no publicada previamente.
4. Token OAuth válido y renovado; `ai_disclosure_applied == True` cuando exista contenido sintético.
5. Verificar tras publicar que el `external_post_id` existe mediante consulta de lectura.
