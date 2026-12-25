#!/usr/bin/env bash

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

ENV_FILE="${ENV_FILE_DEFAULT}"
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env-file)
      ENV_FILE="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    *)
      echo "Usage: $0 [--env-file PATH] [--dry-run]" >&2
      exit 2
      ;;
  esac
done

require_file "${ENV_FILE}"
MODE="$(proxy_mode "${ENV_FILE}")"

if [[ "${MODE}" == "caddy" ]]; then
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    echo "DRY_RUN: TLS is managed automatically by the shared external Caddy"
  else
    echo "TLS is managed automatically by the shared external Caddy; no Certbot action required."
  fi
  exit 0
fi

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "DRY_RUN: would run certbot webroot renew for $(env_value DOMAIN "${ENV_FILE}")"
  echo "DRY_RUN: would reload nginx only after renewal succeeds"
  exit 0
fi

compose_prod "${ENV_FILE}" --profile tools run --rm certbot \
  renew --webroot -w /var/www/certbot
compose_prod "${ENV_FILE}" exec -T nginx nginx -s reload
