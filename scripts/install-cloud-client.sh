#!/bin/bash
# Switch the operator's existing commands only after a healthy cloud check.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
if ! [[ $# == 1 && $1 =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]]; then
  echo 'usage: scripts/install-cloud-client.sh SSH_HOST' >&2
  exit 2
fi
config="$HOME/.cache/ai-quota-monitor"
bin="$HOME/.local/bin"
mkdir -p "$config" "$bin"
new=$(mktemp "$config/.cloud.XXXXXX")
trap 'rm -f "$new"' EXIT
printf '{"version":1,"ssh_host":"%s"}\n' "$1" > "$new"
QUOTA_CLOUD_CONFIG="$new" python3 -B cloud_client.py status
backup=$(mktemp -d "$config/before-cloud.XXXXXX")
for name in quota-now quota-publish quota-doctor; do
  if [[ -e "$bin/$name" ]]; then cp -p "$bin/$name" "$backup/$name"; fi
done
if [[ -e "$config/cloud.json" ]]; then cp -p "$config/cloud.json" "$backup/"; fi
plist="$HOME/Library/LaunchAgents/com.leo.quota-report.plist"
if [[ "$(uname -s)" = Darwin && -f "$plist" ]]; then
  cp -p "$plist" "$backup/"
  job="gui/$(id -u)/com.leo.quota-report"
  launchctl disable "$job"
  if launchctl print "$job" >/dev/null 2>&1; then launchctl bootout "$job"; fi
fi
mv "$new" "$config/cloud.json"
for name in quota-now quota-publish quota-doctor; do
  install -m 0755 scripts/quota-cloud-command.sh "$bin/$name"
done
printf 'Previous client files: %s\n' "$backup"
