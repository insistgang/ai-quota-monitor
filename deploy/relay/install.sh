#!/bin/bash
# Install on the Sub2API host. Run in a private staging directory containing
# only these files, the fixed inventory, and the cloud service's PUBLIC key.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
user=ai-quota-feed
base="/var/lib/$user"
test "$(id -u)" -eq 0
python3 - <<'PY'
from pathlib import Path
import base64, ipaddress, json, re
source = str(ipaddress.ip_address(Path("client-ip").read_text().strip()))
key = Path("relay.pub").read_text().strip().split()
if len(key) < 2 or key[0] != "ssh-ed25519" or not re.fullmatch("[a-zA-Z0-9+/=]+", key[1]):
    raise ValueError("invalid public key")
accounts = json.loads(Path("accounts.json").read_text())
if (not 3 <= len(accounts) <= 5 or sum(a["platform"] == "openai" for a in accounts) != 3
    or len({a["id"] for a in accounts}) != len(accounts)
    or any(set(a) != {"id", "platform"} or type(a["id"]) is not int or a["id"] < 1
           or a["platform"] not in ("openai", "kimi") for a in accounts)):
    raise ValueError("invalid feed inventory")
data = base64.urlsafe_b64encode(json.dumps({"accounts": accounts}).encode()).decode()
Path("accounts.env").write_text("QUOTA_ACCOUNTS=" + data + "\n")
Path("authorized_keys").write_text(
    f'restrict,from="{source}",command="/usr/bin/python3 -I -B /opt/ai-quota-feed/read_feed.py" '
    f'{key[0]} {key[1]} ai-quota-read-only\n')
PY
ssh-keygen -l -f relay.pub >/dev/null
if ! getent passwd "$user" >/dev/null; then
    useradd --system --user-group --home-dir "$base" --shell /bin/sh "$user"
fi
test "$(getent passwd "$user" | cut -d: -f6)" = "$base"
if test -e "$base/.ssh/authorized_keys" && ! cmp -s authorized_keys "$base/.ssh/authorized_keys"; then
    echo 'Existing feed identity differs. Rotate explicitly.' >&2
    exit 1
fi
install -d -m 0755 -o root -g root "/opt/$user" "$base" "$base/.ssh"
install -d -m 0700 -o root -g root "/etc/$user"
install -m 0644 read_feed.py "/opt/$user/"
install -m 0600 sub2api_quota_snapshot.py "/opt/$user/"
install -m 0600 accounts.env "/etc/$user/"
install -m 0644 ai-quota-feed.socket ai-quota-feed@.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now ai-quota-feed.socket
systemctl is-active --quiet ai-quota-feed.socket
install -m 0644 authorized_keys "$base/.ssh/"
