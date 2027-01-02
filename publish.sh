#!/bin/bash
# publish.sh — 已配置云端时触发云站刷新，旧安装沿用本地发布流程。
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${QUOTA_PYTHON_BIN:-python3}"

exec "$PYTHON_BIN" "$SCRIPT_DIR/publish_runtime.py"
