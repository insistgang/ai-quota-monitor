#!/bin/bash
# Install as quota-now, quota-publish, or quota-doctor on an operator Mac.
set -euo pipefail
repo="${QUOTA_MONITOR_HOME:-$HOME/Desktop/个人工具/ai-quota-monitor}"
python="${QUOTA_PYTHON_BIN:-python3}"
case "$(basename "$0")" in
  quota-now|quota-publish) action=publish ;;
  quota-doctor) action=status ;;
  *) echo 'Use quota-now, quota-publish or quota-doctor.' >&2; exit 2 ;;
esac
if (( $# )); then echo 'This command takes no arguments.' >&2; exit 2; fi
exec "$python" -B "$repo/cloud_client.py" "$action"
