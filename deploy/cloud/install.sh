#!/bin/bash
# Called from a fresh release by scripts/deploy-cloud.sh. No credentials in releases.
set -euo pipefail
base=/opt/ai-quota-monitor
config=/etc/ai-quota-monitor
test "$(id -u)" = 0
test "$(dirname "$PWD")" = "$base/releases"
exec 9>"$base/.deploy.lock"
flock -n 9
test -s "$config/service.env"
test -s "$config/subscriptions.md"
test -s "$config/finance.json"
test -s "$config/public-hidden-accounts.json"
runuser -u ai-quota -- /usr/bin/python3 -B -c '
from pathlib import Path
import cloud_server, cloud_sources
accounts = cloud_sources.load_inventory(Path("/etc/ai-quota-monitor"))
print("validated", len(accounts), "account mappings")
'
systemd-analyze verify deploy/cloud/ai-quota-monitor.{socket,service}
old=$(readlink "$base/current" || true)
if test -n "$old"; then
  test -d "$old"
  test -f "$old/deploy/cloud/ai-quota-monitor.service"
  test -f "$old/deploy/cloud/ai-quota-monitor.socket"
fi
activate() {
  ln -s "$1" "$base/.current.$$"
  mv -Tf "$base/.current.$$" "$base/current"
}
rollback() {
  trap - ERR
  if test -n "$old"; then
    install -m 0644 "$old"/deploy/cloud/ai-quota-monitor.{service,socket} /etc/systemd/system/
    activate "$old"
    systemctl daemon-reload
    systemctl restart ai-quota-monitor.service
    echo "Restored $old" >&2
  fi
  exit 1
}
trap rollback ERR
install -m 0644 deploy/cloud/ai-quota-monitor.{service,socket} /etc/systemd/system/
if test -s "$config/mirror.env" && test -s "$config/github-mirror.key"; then
  install -m 0644 deploy/cloud/ai-quota-mirror.{service,path,timer} /etc/systemd/system/
fi
activate "$PWD"
systemctl daemon-reload
systemctl enable --now ai-quota-monitor.socket
systemctl enable ai-quota-monitor.service
systemctl restart ai-quota-monitor.service
if test -s "$config/mirror.env" && test -s "$config/github-mirror.key"; then
  systemctl enable --now ai-quota-mirror.path ai-quota-mirror.timer
fi
curl --retry 3 --retry-all-errors --retry-delay 1 -fsS --max-time 10 \
  --unix-socket /run/ai-quota-monitor.sock http://localhost/api/state
systemctl is-active --quiet ai-quota-monitor.service
trap - ERR
printf '\nRuntime release %s\n' "$PWD"
