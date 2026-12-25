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
DOMAIN="$(env_value DOMAIN "${ENV_FILE}")"
EMAIL="$(env_value LETSENCRYPT_EMAIL "${ENV_FILE}")"

if [[ -z "${DOMAIN}" || -z "${EMAIL}" ]]; then
  echo "ERROR: DOMAIN and LETSENCRYPT_EMAIL are required in ${ENV_FILE}" >&2
  exit 2
fi

LETSENCRYPT_DIR="${DEPLOY_DIR}/letsencrypt"
WEBROOT_DIR="${DEPLOY_DIR}/certbot-webroot"
CERT_PATH="${LETSENCRYPT_DIR}/live/${DOMAIN}/fullchain.pem"

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "DRY_RUN: would request Let's Encrypt certificate for ${DOMAIN}"
  echo "DRY_RUN: certificate dir ${LETSENCRYPT_DIR}"
  echo "DRY_RUN: port 80 must be free while standalone validation runs"
  exit 0
fi

if [[ -s "${CERT_PATH}" ]]; then
  echo "Certificate already exists for ${DOMAIN}; use certbot renew or remove it explicitly."
  exit 0
fi

mkdir -p "${LETSENCRYPT_DIR}" "${WEBROOT_DIR}"
chmod 700 "${LETSENCRYPT_DIR}"

docker run --rm \
  -p 80:80 \
  -v "${LETSENCRYPT_DIR}:/etc/letsencrypt" \
  -v "${WEBROOT_DIR}:/var/www/certbot" \
  certbot/certbot:v2.11.0 certonly \
  --standalone \
  --non-interactive \
  --agree-tos \
  --no-eff-email \
  --email "${EMAIL}" \
  -d "${DOMAIN}"

echo "Certificate ready. Start production with:"
echo "  docker compose --env-file ${ENV_FILE} -f ${COMPOSE_FILE_DEFAULT} up -d --build"
