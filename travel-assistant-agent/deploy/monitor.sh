#!/usr/bin/env bash

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

ENV_FILE="${ENV_FILE_DEFAULT}"
ALERT_URL_FILE="${ALERT_WEBHOOK_URL_FILE:-}"
BACKUP_DIR="${DEPLOY_DIR}/backups"
TLS_WARNING_DAYS=""
BACKUP_MAX_AGE_HOURS=""
DISK_WARNING_PERCENT=""
MIN_DOCUMENTS=""
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env-file)
      ENV_FILE="$2"
      shift 2
      ;;
    --alert-url-file)
      ALERT_URL_FILE="$2"
      shift 2
      ;;
    --backup-dir)
      BACKUP_DIR="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    *)
      echo "Usage: $0 [--env-file PATH] [--alert-url-file PATH] [--backup-dir PATH] [--dry-run]" >&2
      exit 2
      ;;
  esac
done

require_file "${ENV_FILE}"
DOMAIN="$(env_value DOMAIN "${ENV_FILE}")"
[[ -n "${DOMAIN}" ]] || { echo "ERROR: DOMAIN is required" >&2; exit 2; }

TLS_WARNING_DAYS="${TLS_WARNING_DAYS:-$(env_value TLS_WARNING_DAYS "${ENV_FILE}")}"
BACKUP_MAX_AGE_HOURS="${BACKUP_MAX_AGE_HOURS:-$(env_value BACKUP_MAX_AGE_HOURS "${ENV_FILE}")}"
DISK_WARNING_PERCENT="${DISK_WARNING_PERCENT:-$(env_value DISK_USAGE_WARNING_PERCENT "${ENV_FILE}")}"
MIN_DOCUMENTS="${MIN_DOCUMENTS:-$(env_value MIN_LOCAL_RAG_DOCUMENTS "${ENV_FILE}")}"
TLS_WARNING_DAYS="${TLS_WARNING_DAYS:-14}"
BACKUP_MAX_AGE_HOURS="${BACKUP_MAX_AGE_HOURS:-36}"
DISK_WARNING_PERCENT="${DISK_WARNING_PERCENT:-85}"
MIN_DOCUMENTS="${MIN_DOCUMENTS:-1304}"

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "DRY_RUN: public health/readiness https://${DOMAIN}"
  echo "DRY_RUN: minimum local RAG documents ${MIN_DOCUMENTS}"
  echo "DRY_RUN: TLS warning ${TLS_WARNING_DAYS} days"
  echo "DRY_RUN: backup maximum age ${BACKUP_MAX_AGE_HOURS} hours"
  echo "DRY_RUN: disk warning ${DISK_WARNING_PERCENT} percent"
  echo "DRY_RUN: webhook configured=$([[ -n "${ALERT_URL_FILE}" && -s "${ALERT_URL_FILE}" ]] && echo yes || echo no)"
  exit 0
fi

FAILURES=()
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/travel-monitor.XXXXXX")"
cleanup() {
  rm -rf "${TMP_DIR}"
}
trap cleanup EXIT

READY_FILE="${TMP_DIR}/ready.json"
if ! curl -fsS --max-time 10 "https://${DOMAIN}/api/v1/health" > "${TMP_DIR}/health.json"; then
  FAILURES+=("public /health request failed")
fi
if ! curl -fsS --max-time 15 "https://${DOMAIN}/api/v1/ready" > "${READY_FILE}"; then
  FAILURES+=("public /ready request failed")
else
  if ! python3 - "${READY_FILE}" "${MIN_DOCUMENTS}" <<'PY'
import json
import sys

payload = json.load(open(sys.argv[1], encoding="utf-8"))
minimum = int(sys.argv[2])
capabilities = payload.get("capabilities") or {}
ok = (
    payload.get("status") == "ready"
    and payload.get("degraded") is False
    and capabilities.get("rag_ready") is True
    and int(capabilities.get("local_documents") or 0) >= minimum
)
raise SystemExit(0 if ok else 1)
PY
  then
    FAILURES+=("readiness is degraded, RAG is not ready, or local document count is below ${MIN_DOCUMENTS}")
  fi
fi

if ! openssl s_client -servername "${DOMAIN}" -connect "${DOMAIN}:443" </dev/null \
  > "${TMP_DIR}/tls.pem" 2>/dev/null \
  || ! openssl x509 -in "${TMP_DIR}/tls.pem" -noout -checkend "$((TLS_WARNING_DAYS * 86400))" >/dev/null; then
  FAILURES+=("TLS certificate is invalid or expires within ${TLS_WARNING_DAYS} days")
fi

DISK_USED="$(df -P "${ROOT_DIR}" | awk 'NR==2 {gsub(/%/, "", $5); print $5}')"
if [[ ! "${DISK_USED}" =~ ^[0-9]+$ || "${DISK_USED}" -ge "${DISK_WARNING_PERCENT}" ]]; then
  FAILURES+=("root filesystem usage is ${DISK_USED:-unknown}% (threshold ${DISK_WARNING_PERCENT}%)")
fi

LATEST_BACKUP="$({ find "${BACKUP_DIR}" -maxdepth 1 -type f -name 'travel-assistant-*.dump.enc' -printf '%T@ %p\n' 2>/dev/null || true; } | sort -nr | head -n1 | cut -d' ' -f2-)"
if [[ -z "${LATEST_BACKUP}" ]]; then
  FAILURES+=("no encrypted PostgreSQL backup found in ${BACKUP_DIR}")
else
  BACKUP_AGE_SECONDS="$(( $(date +%s) - $(stat -c %Y "${LATEST_BACKUP}") ))"
  if (( BACKUP_AGE_SECONDS > BACKUP_MAX_AGE_HOURS * 3600 )); then
    FAILURES+=("latest backup is older than ${BACKUP_MAX_AGE_HOURS} hours")
  fi
fi

RUNNING_SERVICES="$(compose_prod "${ENV_FILE}" ps --status running --services 2>/dev/null || true)"
MODE="$(proxy_mode "${ENV_FILE}")"
REQUIRED_SERVICES=(api worker postgres)
if [[ "${MODE}" != "caddy" ]]; then
  REQUIRED_SERVICES+=(nginx)
fi
for service in "${REQUIRED_SERVICES[@]}"; do
  if ! grep -qx "${service}" <<<"${RUNNING_SERVICES}"; then
    FAILURES+=("service is not running: ${service}")
  fi
done

if (( ${#FAILURES[@]} > 0 )); then
  MESSAGE="$(printf '%s; ' "${FAILURES[@]}")"
  echo "ALERT: ${MESSAGE}" >&2
  if [[ -n "${ALERT_URL_FILE}" ]]; then
    require_file "${ALERT_URL_FILE}"
    python3 - "${MESSAGE}" > "${TMP_DIR}/alert.json" <<'PY'
import json
import sys

print(json.dumps({"service": "travel-assistant-agent", "severity": "critical", "message": sys.argv[1]}, ensure_ascii=False))
PY
    WEBHOOK_URL="$(tr -d '\r\n' < "${ALERT_URL_FILE}")"
    curl -fsS --max-time 10 -H "Content-Type: application/json" \
      --data-binary "@${TMP_DIR}/alert.json" "${WEBHOOK_URL}" >/dev/null || \
      echo "ALERT: webhook delivery failed" >&2
  fi
  exit 1
fi

echo "OK: health, readiness, TLS, disk, backup and services are healthy."
