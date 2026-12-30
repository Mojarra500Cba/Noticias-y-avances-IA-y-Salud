#!/usr/bin/env bash
set -euo pipefail

# Restauración verificada en base de datos destino (preferiblemente limpia o de prueba DR).
# Uso: ./infra/scripts/restore_pg.sh <archivo.dump|archivo.dump.age> [target_db]

BACKUP_FILE="${1:-}"
TARGET_DB="${2:-newsroom_restore_test}"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-newsroom-postgres}"
POSTGRES_USER="${POSTGRES_USER:-newsroom_admin}"

if [[ -z "${BACKUP_FILE}" || ! -f "${BACKUP_FILE}" ]]; then
  echo "Uso: $0 <archivo.dump|archivo.dump.age> [target_db]" >&2
  exit 1
fi

WORK_FILE="${BACKUP_FILE}"
TMP_DEC=""
cleanup() {
  if [[ -n "${TMP_DEC}" && -f "${TMP_DEC}" ]]; then
    rm -f "${TMP_DEC}"
  fi
}
trap cleanup EXIT

if [[ "${BACKUP_FILE}" == *.age ]]; then
  : "${AGE_IDENTITY_FILE:?Definir AGE_IDENTITY_FILE con la ruta a la clave privada age}"
  TMP_DEC="$(mktemp)"
  age -d -i "${AGE_IDENTITY_FILE}" -o "${TMP_DEC}" "${BACKUP_FILE}"
  WORK_FILE="${TMP_DEC}"
fi

echo "[restore] Recreando base de datos destino: ${TARGET_DB}"
docker exec -i "${POSTGRES_CONTAINER}" psql -U "${POSTGRES_USER}" -d postgres -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE IF EXISTS \"${TARGET_DB}\";" \
  -c "CREATE DATABASE \"${TARGET_DB}\";"

echo "[restore] Restaurando ${WORK_FILE} -> ${TARGET_DB}..."
cat "${WORK_FILE}" | docker exec -i "${POSTGRES_CONTAINER}" pg_restore -U "${POSTGRES_USER}" -d "${TARGET_DB}" --no-owner --clean --if-exists

echo "[restore] Verificando tablas críticas..."
docker exec -i "${POSTGRES_CONTAINER}" psql -U "${POSTGRES_USER}" -d "${TARGET_DB}" -c "\dt" \
  -c "SELECT global_auto_publish_kill_switch, tech_auto_publish_enabled, medical_auto_publish_enabled FROM publishing_policies WHERE id = 1;"
echo "[restore] Restauración completada."
