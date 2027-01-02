#!/bin/bash
# Optional compatibility redirect on the old Aliyun projects mirror only.
set -euo pipefail
site=$(readlink -f /etc/nginx/sites-enabled/projects.insistgang.top)
test -f "$site"
backup=$(mktemp -d /opt/ai-quota-monitor/legacy-backup-XXXXXXXX)
cp -p "$site" "$backup/site"
trap 'cp -p "$backup/site" "$site"' ERR
python3 - "$site" <<'PY'
from pathlib import Path
import sys
site = Path(sys.argv[1])
text = site.read_text()
marker = '    location /ai-quota-monitor/ {'
if (text.count(marker) != 1 or 'server_name projects.insistgang.top;' not in text
        or 'alias /var/www/projects/ai-quota-monitor/docs/;' not in text):
    raise SystemExit('legacy mirror not recognised')
if 'location = /ai-quota-monitor/ {' not in text:
    base = '/ai-quota-monitor/'
    lines = [
        '    location = /ai-quota-monitor { return 302 https://ops.insistgang.top/ai-quota-monitor/; }'
    ]
    for page in ('', 'index.html', 'history.html', 'subscriptions.html'):
        lines.append(f'    location = {base}{page} {{ return 302 https://ops.insistgang.top{base}{page}; }}')
    site.write_text(text.replace(marker, '\n'.join(lines)+'\n'+marker))
PY
nginx -t
systemctl reload nginx
trap - ERR
echo "Prior mirror configuration: $backup"
