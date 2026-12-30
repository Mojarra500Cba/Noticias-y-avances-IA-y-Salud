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

FINAL_FILE="${OUT_SQL}"
if [[ -n "${AGE_PUBLIC_RECIPIENT:-}" ]]; then
  if command -v age >/dev/null 2>&1; then
    age -r "${AGE_PUBLIC_RECIPIENT}" -o "${OUT_SQL}.age" "${OUT_SQL}"
    rm -f "${OUT_SQL}"
    FINAL_FILE="${OUT_SQL}.age"
    echo "[backup] Cifrado completado: ${FINAL_FILE}"
  else
    echo "[backup] ERROR: AGE_PUBLIC_RECIPIENT configurado pero 'age' no está instalado." >&2
    exit 1
  fi
else
  echo "[backup] Aviso: AGE_PUBLIC_RECIPIENT vacío; backup local sin cifrar: ${FINAL_FILE}"
fi

# Subida opcional a Cloudflare R2 (solo si las credenciales y rclone/aws están configurados)
if [[ -n "${R2_ACCOUNT_ID:-}" && -n "${R2_BUCKET_BACKUPS:-}" ]]; then
  R2_ENDPOINT="https://${R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
  if command -v aws >/dev/null 2>&1 && [[ -n "${R2_ACCESS_KEY_ID:-}" && -n "${R2_SECRET_ACCESS_KEY:-}" ]]; then
    AWS_ACCESS_KEY_ID="${R2_ACCESS_KEY_ID}" \
    AWS_SECRET_ACCESS_KEY="${R2_SECRET_ACCESS_KEY}" \
      aws s3 cp "${FINAL_FILE}" "s3://${R2_BUCKET_BACKUPS}/postgres/$(basename "${FINAL_FILE}")" \
      --endpoint-url "${R2_ENDPOINT}" --region auto
    echo "[backup] Subido a Cloudflare R2: ${R2_BUCKET_BACKUPS}/postgres/$(basename "${FINAL_FILE}")"
  else
    echo "[backup] Aviso: R2 configurado pero falta aws-cli o credenciales; backup conservado localmente."
  fi
fi

find "${BACKUP_DIR}" -type f \( -name 'newsroom_*.dump' -o -name 'newsroom_*.dump.age' \) -mtime +"${RETENTION_DAYS}" -delete
echo "[backup] Completado (retención: ${RETENTION_DAYS} días)."
