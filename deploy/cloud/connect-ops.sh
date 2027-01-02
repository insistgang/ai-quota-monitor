#!/bin/bash
# Enable a single authenticated location in an existing OPS TLS virtual host.
set -euo pipefail
site=$(readlink -f "/etc/nginx/sites-enabled/ops.insistgang.top")
snippet=/etc/nginx/snippets/ai-quota-monitor.conf
root=/opt/ai-quota-monitor
backup=$(mktemp -d "$root/nginx-backup-XXXXXXXX")
cp -p "$site" "$backup/site"
if test -e "$snippet"; then cp -p "$snippet" "$backup/snippet"; fi
rollback() {
  cp -p "$backup/site" "$site"
  if test -e "$backup/snippet"; then cp -p "$backup/snippet" "$snippet"; else rm -f "$snippet"; fi
}
trap rollback ERR
test -S /run/ai-quota-monitor.sock
install -m 0644 "$root/current/deploy/cloud/ai-quota-monitor.conf" "$snippet"
python3 - "$site" <<'PY'
from pathlib import Path
import sys
p=Path(sys.argv[1])
content=p.read_text()
line='    include /etc/nginx/snippets/ai-quota-monitor.conf;'
marker='    include /etc/nginx/snippets/portal-auth-locations.inc;'
if line not in content:
    if (content.count(marker) != 1 or 'auth_request /_portal_auth_verify;' not in content
            or '/ai-quota-monitor' in content):
        raise SystemExit("cannot identify a unique authenticated OPS site")
    p.write_text(content.replace(marker, marker+'\n'+line))
PY
nginx -t
systemctl reload nginx
trap - ERR
echo "Prior configuration: $backup"
