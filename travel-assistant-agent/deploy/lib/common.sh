#!/usr/bin/env bash

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
ROOT_DIR="$(cd "${DEPLOY_DIR}/.." && pwd)"
ENV_FILE_DEFAULT="${ROOT_DIR}/.env.production"
COMPOSE_FILE_DEFAULT="${ROOT_DIR}/docker-compose.prod.yml"

env_value() {
  local key="$1"
  local file="${2:-${ENV_FILE_DEFAULT}}"
  awk -F= -v wanted="${key}" '
    $0 !~ /^[[:space:]]*#/ && $1 == wanted {
      sub(/^[^=]*=/, "")
      gsub(/\r$/, "")
      print
      exit
    }
  ' "${file}"
}

require_file() {
  local path="$1"
  if [[ ! -f "${path}" ]]; then
    echo "ERROR: required file not found: ${path}" >&2
    exit 2
  fi
}

compose_prod() {
  local env_file="$1"
  shift
  local configured_files="${TRAVEL_COMPOSE_FILE:-$(env_value TRAVEL_COMPOSE_FILE "${env_file}")}"
  configured_files="${configured_files:-docker-compose.prod.yml}"
  local -a compose_args=()
  local file
  IFS=':' read -r -a compose_files <<<"${configured_files}"
  for file in "${compose_files[@]}"; do
    [[ "${file}" = /* ]] || file="${ROOT_DIR}/${file}"
    compose_args+=(-f "${file}")
  done
  docker compose \
    --env-file "${env_file}" \
    "${compose_args[@]}" \
    "$@"
}

proxy_mode() {
  local env_file="$1"
  local mode="${PROXY_MODE:-$(env_value PROXY_MODE "${env_file}")}"
  echo "${mode:-nginx}"
}
