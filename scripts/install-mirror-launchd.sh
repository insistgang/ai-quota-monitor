#!/bin/bash
# 安装公开镜像的 launchd 任务：每小时第 45 分把云端已发布快照同步到旧 GitHub Pages。
set -euo pipefail

cd "$(dirname "$0")/.."
if [[ "$(uname -s)" != Darwin ]]; then
  echo 'install-mirror-launchd.sh 仅支持 macOS' >&2
  exit 2
fi

bin="$HOME/.local/bin"
agents="$HOME/Library/LaunchAgents"
logs="$HOME/Library/Logs/ai-quota-monitor"
source_entry="scripts/quota-mirror-launchd.sh"
source_example="examples/com.leo.quota-mirror.plist"

test -f "$source_entry"
test -f "$source_example"
mkdir -p "$bin" "$agents" "$logs"
install -m 0755 "$source_entry" "$bin/quota-mirror"
plist="$agents/com.leo.quota-mirror.plist"
sed "s#/Users/YOURNAME#$HOME#g" "$source_example" > "$plist"
chmod 0644 "$plist"
plutil -lint "$plist" >/dev/null

job="gui/$(id -u)/com.leo.quota-mirror"
launchctl enable "$job" 2>/dev/null || true
if launchctl print "$job" >/dev/null 2>&1; then
  launchctl bootout "$job"
fi
launchctl bootstrap "gui/$(id -u)" "$plist"
printf '%s\n' "installed: $bin/quota-mirror"
printf '%s\n' "plist: $plist"
printf '%s\n' "logs: $logs/mirror.stdout.log、$logs/mirror.stderr.log"
