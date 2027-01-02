#!/bin/bash
# Ship the runtime allowlist only. Provision private inputs once before running.
set -euo pipefail
cd "$(dirname "$0")/.."
if ! [[ $# == 1 && $1 =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ ]]; then
  echo 'usage: scripts/deploy-cloud.sh SSH_HOST' >&2
  exit 2
fi
export COPYFILE_DISABLE=1
tar --no-xattrs -czf - quota_report.py agy_quota.py kimi_quota.py sub2api_quota.py \
  cloud_sources.py cloud_runtime.py cloud_server.py cloud_client.py scripts/sub2api_quota_snapshot.py \
  dashboard/*.css dashboard/*.js dashboard/leo.svg docs/apple-touch-icon.png docs/favicon-32.png \
  deploy/cloud/ai-quota-monitor.{service,socket,conf} deploy/cloud/install.sh \
  deploy/cloud/sync-github-mirror.py deploy/cloud/ai-quota-mirror.{service,path,timer} |
ssh -T -o StrictHostKeyChecking=yes -o BatchMode=yes -o ConnectTimeout=12 "$1" '
  set -eu
  base=/opt/ai-quota-monitor
  install -d -m 0755 "$base/releases"
  release=$(mktemp -d "$base/releases/$(date +%Y%m%d-%H%M%S)-XXXXXX")
  cd "$release"
  tar --no-same-owner -xzf -
  chmod 0755 .
  bash deploy/cloud/install.sh
'
