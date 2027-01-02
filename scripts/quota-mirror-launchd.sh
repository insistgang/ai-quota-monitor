#!/bin/bash
# 公开镜像 launchd 入口：把云端当前发布批次的脱敏三页同步到旧 GitHub Pages。
# 与 quota-publish 相同，入口必须安装在 Documents 之外，避免 macOS TCC 拒绝启动。
set -euo pipefail

TASK_USER_HOME="${HOME:?HOME is required}"
REPO="${QUOTA_MONITOR_HOME:-$TASK_USER_HOME/Desktop/个人工具/ai-quota-monitor}"
PYTHON_BIN="${QUOTA_PYTHON_BIN:-}"

if [[ -z "$PYTHON_BIN" ]]; then
  PYTHON_BIN="$(command -v python3 || true)"
fi
if [[ -z "$PYTHON_BIN" || ! -x "$PYTHON_BIN" ]]; then
  printf '%s\n' "quota monitor python3 executable missing" >&2
  exit 1
fi
if [[ ! -f "$REPO/publish_runtime.py" ]]; then
  printf '%s\n' "quota monitor runtime missing: $REPO/publish_runtime.py" >&2
  exit 1
fi

exec "$PYTHON_BIN" "$REPO/publish_runtime.py" --mirror
