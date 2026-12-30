#!/usr/bin/env bash
set -euo pipefail

# Backup diario PostgreSQL -> archivo local comprimido (y cifrado con age si AGE_PUBLIC_RECIPIENT está definido).
# Subida opcional a Cloudflare R2 vía rclone/aws-cli cuando se configure en cloud.

BACKUP_DIR="${BACKUP_DIR:-./backups}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-newsroom-postgres}"
POSTGRES_DB="${POSTGRES_DB:-newsroom}"
POSTGRES_USER="${POSTGRES_USER:-newsroom_admin}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_SQL="${BACKUP_DIR}/newsroom_${TIMESTAMP}.dump"

mkdir -p "${BACKUP_DIR}"
echo "[backup] Generando dump consistente de ${POSTGRES_DB}..."
docker exec -i "${POSTGRES_CONTAINER}" pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc > "${OUT_SQL}"

if [[ -n "${AGE_PUBLIC_RECIPIENT:-}" ]]; then
  if command -v age >/dev/null 2>&1; then
    age -r "${AGE_PUBLIC_RECIPIENT}" -o "${OUT_SQL}.age" "${OUT_SQL}"
    rm -f "${OUT_SQL}"
    echo "[backup] Cifrado completado: ${OUT_SQL}.age"
  else
    echo "[backup] ERROR: AGE_PUBLIC_RECIPIENT configurado pero 'age' no está instalado." >&2
    exit 1
  fi
else
  echo "[backup] Aviso: AGE_PUBLIC_RECIPIENT vacío; backup local sin cifrar: ${OUT_SQL}"
fi

find "${BACKUP_DIR}" -type f \( -name 'newsroom_*.dump' -o -name 'newsroom_*.dump.age' \) -mtime +"${RETENTION_DAYS}" -delete
echo "[backup] Completado (retención: ${RETENTION_DAYS} días)."
