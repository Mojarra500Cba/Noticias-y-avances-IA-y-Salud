#!/usr/bin/env bash
set -euo pipefail

# Control operativo del Global Kill Switch en PostgreSQL + Redis.
# Uso: ./infra/scripts/kill_switch.sh <on|off|status> [actor]

ACTION="${1:-status}"
ACTOR="${2:-cli_admin}"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-newsroom-postgres}"
REDIS_CONTAINER="${REDIS_CONTAINER:-newsroom-redis}"
POSTGRES_DB="${POSTGRES_DB:-newsroom}"
POSTGRES_USER="${POSTGRES_USER:-newsroom_admin}"

export REDISCLI_AUTH="${REDIS_PASSWORD:-}"

case "${ACTION}" in
  on)
    docker exec -e REDISCLI_AUTH -i "${REDIS_CONTAINER}" redis-cli SET newsroom:kill_switch 1 >/dev/null
    docker exec -i "${POSTGRES_CONTAINER}" psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -v ON_ERROR_STOP=1 -v actor="${ACTOR}" <<'SQL'
UPDATE publishing_policies SET global_auto_publish_kill_switch = TRUE, updated_by = :'actor' WHERE id = 1;
INSERT INTO audit_events (trace_id, actor, action, entity_type, entity_id, payload_json)
VALUES (gen_random_uuid(), :'actor', 'kill_switch_enabled', 'publishing_policies', '1', '{"source":"cli"}'::jsonb);
SQL
    echo "[kill-switch] ACTIVADO (toda publicación automática DETENIDA)."
    ;;
  off)
    echo "[kill-switch] ADVERTENCIA: Reactivando permisos según publishing_policies (tech/medical mantienen sus flags independientes)."
    docker exec -i "${POSTGRES_CONTAINER}" psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -v ON_ERROR_STOP=1 -v actor="${ACTOR}" <<'SQL'
UPDATE publishing_policies SET global_auto_publish_kill_switch = FALSE, updated_by = :'actor' WHERE id = 1;
INSERT INTO audit_events (trace_id, actor, action, entity_type, entity_id, payload_json)
VALUES (gen_random_uuid(), :'actor', 'kill_switch_disabled', 'publishing_policies', '1', '{"source":"cli"}'::jsonb);
SQL
    docker exec -e REDISCLI_AUTH -i "${REDIS_CONTAINER}" redis-cli SET newsroom:kill_switch 0 >/dev/null
    echo "[kill-switch] DESACTIVADO."
    ;;
  status)
    echo "--- Redis ---"
    docker exec -e REDISCLI_AUTH -i "${REDIS_CONTAINER}" redis-cli GET newsroom:kill_switch || true
    echo "--- PostgreSQL ---"
    docker exec -i "${POSTGRES_CONTAINER}" psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" \
      -c "SELECT global_auto_publish_kill_switch, tech_auto_publish_enabled, medical_auto_publish_enabled, updated_by, updated_at FROM publishing_policies WHERE id = 1;"
    ;;
  *)
    echo "Uso: $0 <on|off|status> [actor]" >&2
    exit 1
    ;;
esac
