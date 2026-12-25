#!/usr/bin/env bash

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

ENV_FILE="${ENV_FILE_DEFAULT}"
OUTPUT_DIR="${DEPLOY_DIR}/backups"
KEY_FILE=""
RETENTION_DAYS=""
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env-file)
      ENV_FILE="$2"
      shift 2
      ;;
    --output-dir)
      OUTPUT_DIR="$2"
      shift 2
      ;;
    --key-file)
      KEY_FILE="$2"
      shift 2
      ;;
    --retention-days)
      RETENTION_DAYS="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    *)
      echo "Usage: $0 [--env-file PATH] [--output-dir PATH] --key-file PATH [--retention-days N] [--dry-run]" >&2
      exit 2
      ;;
  esac
done

require_file "${ENV_FILE}"
KEY_FILE="${KEY_FILE:-${BACKUP_ENCRYPTION_KEY_FILE:-}}"
RETENTION_DAYS="${RETENTION_DAYS:-$(env_value BACKUP_RETENTION_DAYS "${ENV_FILE}")}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

if [[ -z "${KEY_FILE}" ]]; then
  echo "ERROR: --key-file or BACKUP_ENCRYPTION_KEY_FILE is required; backups must be encrypted." >&2
  exit 2
fi
require_file "${KEY_FILE}"
if [[ ! "${RETENTION_DAYS}" =~ ^[0-9]+$ || "${RETENTION_DAYS}" -lt 1 ]]; then
  echo "ERROR: retention days must be a positive integer" >&2
  exit 2
fi

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BASENAME="travel-assistant-${TIMESTAMP}.dump.enc"
FINAL_PATH="${OUTPUT_DIR}/${BASENAME}"
CHECKSUM_PATH="${FINAL_PATH}.sha256"

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "DRY_RUN: would dump PostgreSQL through compose and encrypt with AES-256 using ${KEY_FILE}"
  echo "DRY_RUN: output ${FINAL_PATH}"
  echo "DRY_RUN: retention ${RETENTION_DAYS} days"
  exit 0
fi

mkdir -p "${OUTPUT_DIR}"
chmod 700 "${OUTPUT_DIR}"
umask 077

TEMP_PATH="${OUTPUT_DIR}/.${BASENAME}.tmp"
cleanup() {
  rm -f "${TEMP_PATH}"
}
trap cleanup EXIT

compose_prod "${ENV_FILE}" exec -T postgres sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner --no-privileges' \
  | openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt \
      -pass "file:${KEY_FILE}" -out "${TEMP_PATH}"

mv "${TEMP_PATH}" "${FINAL_PATH}"
trap - EXIT
(cd "${OUTPUT_DIR}" && sha256sum "${BASENAME}" > "${BASENAME}.sha256")

find "${OUTPUT_DIR}" -type f \
  \( -name 'travel-assistant-*.dump.enc' -o -name 'travel-assistant-*.dump.enc.sha256' \) \
  -mtime "+${RETENTION_DAYS}" -delete

echo "Backup complete: ${FINAL_PATH}"
