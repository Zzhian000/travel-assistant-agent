#!/usr/bin/env bash

set -Eeuo pipefail

CADDYFILE=""
CADDY_CONTAINER=""
DOMAIN=""
UPSTREAM="travel-agent-api:8000"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --caddyfile)
      CADDYFILE="$2"
      shift 2
      ;;
    --container)
      CADDY_CONTAINER="$2"
      shift 2
      ;;
    --domain)
      DOMAIN="$2"
      shift 2
      ;;
    --upstream)
      UPSTREAM="$2"
      shift 2
      ;;
    *)
      echo "Usage: $0 --domain DOMAIN --caddyfile PATH --container NAME [--upstream HOST:PORT]" >&2
      exit 2
      ;;
  esac
done

[[ "${DOMAIN}" =~ ^[a-z0-9.-]+$ ]] || { echo "ERROR: valid --domain is required" >&2; exit 2; }
[[ -n "${CADDYFILE}" ]] || { echo "ERROR: --caddyfile is required" >&2; exit 2; }
[[ -n "${CADDY_CONTAINER}" ]] || { echo "ERROR: --container is required" >&2; exit 2; }
[[ "${UPSTREAM}" =~ ^[A-Za-z0-9_.-]+:[0-9]+$ ]] || { echo "ERROR: invalid --upstream" >&2; exit 2; }
[[ -f "${CADDYFILE}" ]] || { echo "ERROR: Caddyfile not found: ${CADDYFILE}" >&2; exit 2; }
docker inspect "${CADDY_CONTAINER}" >/dev/null 2>&1 || {
  echo "ERROR: Caddy container not found: ${CADDY_CONTAINER}" >&2
  exit 2
}

IS_IP=0
if [[ "${DOMAIN}" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
  IS_IP=1
  if ! grep -Eq '^[[:space:]]*default_sni[[:space:]]+' "${CADDYFILE}"; then
    echo "ERROR: IP certificate mode requires a global 'default_sni ${DOMAIN}' in ${CADDYFILE}" >&2
    exit 2
  fi
fi

BEGIN_MARKER="# BEGIN travel-assistant-agent"
END_MARKER="# END travel-assistant-agent"
if grep -Fq "${BEGIN_MARKER}" "${CADDYFILE}"; then
  echo "Travel Caddy site is already installed in ${CADDYFILE}."
  exit 0
fi

BACKUP="${CADDYFILE}.backup-travel-agent-$(date -u +%Y%m%dT%H%M%SZ)"
cp -a "${CADDYFILE}" "${BACKUP}"
umask 022
SITE_ADDRESS="${DOMAIN}"
TLS_BLOCK=""
if [[ "${IS_IP}" -eq 1 ]]; then
  SITE_ADDRESS="https://${DOMAIN}"
  TLS_BLOCK=$'\n  tls {\n    issuer acme {\n      profile shortlived\n    }\n  }'
fi
cat >>"${CADDYFILE}" <<EOF

${BEGIN_MARKER}
${SITE_ADDRESS} {${TLS_BLOCK}
  encode zstd gzip
  reverse_proxy ${UPSTREAM}

  header {
    Strict-Transport-Security "max-age=31536000; includeSubDomains"
    X-Content-Type-Options "nosniff"
    X-Frame-Options "DENY"
    Referrer-Policy "strict-origin-when-cross-origin"
  }

  log {
    output stdout
    format json
  }
}
${END_MARKER}
EOF

if ! docker exec "${CADDY_CONTAINER}" caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null; then
  cp -a "${BACKUP}" "${CADDYFILE}"
  echo "ERROR: Caddy validation failed; restored ${CADDYFILE} from ${BACKUP}" >&2
  exit 1
fi

if ! docker exec "${CADDY_CONTAINER}" caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null; then
  cp -a "${BACKUP}" "${CADDYFILE}"
  docker exec "${CADDY_CONTAINER}" caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null || true
  echo "ERROR: Caddy reload failed; restored ${CADDYFILE}" >&2
  exit 1
fi

echo "Installed https://${DOMAIN} -> ${UPSTREAM}; backup=${BACKUP}"
