#!/usr/bin/env bash

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

DRY_RUN=0
for arg in "$@"; do
  case "${arg}" in
    --dry-run)
      DRY_RUN=1
      ;;
    *)
      echo "Usage: $0 [--dry-run]" >&2
      exit 2
      ;;
  esac
done

if [[ "${EUID}" -ne 0 && "${DRY_RUN}" -eq 0 ]]; then
  echo "ERROR: run as root on the production server" >&2
  exit 1
fi

require_file /etc/travel-agent/backup.key
if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "DRY_RUN: would install backup, monitor and TLS renewal systemd units"
  echo "DRY_RUN: timers backup/daily, monitor/5m, TLS/12h"
  exit 0
fi

install -d -m 0755 /var/backups/travel-assistant-agent
install -m 0644 "${DEPLOY_DIR}/systemd/"*.service "${DEPLOY_DIR}/systemd/"*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now \
  travel-agent-backup.timer \
  travel-agent-monitor.timer \
  travel-agent-tls-renew.timer

echo "Installed timers:"
systemctl --no-pager --full list-timers 'travel-agent-*'
