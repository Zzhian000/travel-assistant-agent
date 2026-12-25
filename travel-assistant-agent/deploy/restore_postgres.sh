#!/usr/bin/env bash

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

ENV_FILE="${ENV_FILE_DEFAULT}"
BACKUP_FILE=""
KEY_FILE=""
TARGET_DB="travel_assistant_restore"
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env-file)
      ENV_FILE="$2"
      shift 2
      ;;
    --backup)
      BACKUP_FILE="$2"
      shift 2
      ;;
    --key-file)
      KEY_FILE="$2"
      shift 2
      ;;
    --target-db)
      TARGET_DB="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    *)
      echo "Usage: $0 --backup PATH --key-file PATH [--target-db NAME] [--env-file PATH] [--dry-run]" >&2
      exit 2
      ;;
  esac
done

require_file "${ENV_FILE}"
[[ -n "${BACKUP_FILE}" ]] || { echo "ERROR: --backup is required" >&2; exit 2; }
KEY_FILE="${KEY_FILE:-${BACKUP_ENCRYPTION_KEY_FILE:-}}"
[[ -n "${KEY_FILE}" ]] || { echo "ERROR: --key-file is required" >&2; exit 2; }
require_file "${BACKUP_FILE}"
require_file "${KEY_FILE}"
require_file "${BACKUP_FILE}.sha256"
[[ "${TARGET_DB}" =~ ^[a-z_][a-z0-9_]{0,62}$ ]] || {
  echo "ERROR: invalid target database name" >&2
  exit 2
}

(cd "$(dirname "${BACKUP_FILE}")" && sha256sum -c "$(basename "${BACKUP_FILE}").sha256")

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "DRY_RUN: backup checksum verified"
  echo "DRY_RUN: would decrypt into temporary space and restore to new database ${TARGET_DB}"
  echo "DRY_RUN: live database is not overwritten"
  exit 0
fi

RESTORE_TMP="$(mktemp "${TMPDIR:-/tmp}/travel-restore.XXXXXX.dump")"
cleanup() {
  rm -f "${RESTORE_TMP}"
}
trap cleanup EXIT
umask 077

openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass "file:${KEY_FILE}" \
  -in "${BACKUP_FILE}" -out "${RESTORE_TMP}"

compose_prod "${ENV_FILE}" exec -T postgres sh -c \
  'createdb -U "$POSTGRES_USER" "$1"' sh "${TARGET_DB}"
compose_prod "${ENV_FILE}" exec -T postgres sh -c \
  'pg_restore -U "$POSTGRES_USER" -d "$1" --no-owner --no-privileges --exit-on-error' \
  sh "${TARGET_DB}" < "${RESTORE_TMP}"
compose_prod "${ENV_FILE}" exec -T postgres sh -c \
  'psql -U "$POSTGRES_USER" -d "$1" -v ON_ERROR_STOP=1 -Atc "select count(*) from schema_migrations"' \
  sh "${TARGET_DB}"

echo "Restore drill complete in isolated database ${TARGET_DB}; production database was not overwritten."
