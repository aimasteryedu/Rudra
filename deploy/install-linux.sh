#!/usr/bin/env bash
# Install the native VPS application and its systemd unit.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }

root="$(cd "$(dirname "$0")/.." && pwd)"
app=/opt/rudra-ai
config=/etc/rudra-ai/rudra.env
if [[ ! -f "$config" ]]; then
  install -d -m 0750 /etc/rudra-ai
  install -m 0600 "$root/deploy/.env.example" "$config"
  echo "Set RUDRA_PUBLIC_URL and RUDRA_ADMIN_TOKEN in $config before running this again."
  exit 0
fi
if ! grep -Eq '^RUDRA_ADMIN_TOKEN=[A-Za-z0-9_-]{32,}$' "$config" ||
   ! grep -Eq '^RUDRA_PUBLIC_URL=https://[^/]+/?$' "$config"; then
  echo "Set the HTTPS hub origin and a strong URL-safe access key in $config."
  exit 1
fi

apt-get update -qq
apt-get install -y -qq python3 python3-venv git ca-certificates
id rudra >/dev/null 2>&1 || useradd --system --user-group --home-dir /var/lib/rudra-ai --shell /usr/sbin/nologin rudra
install -d "$app"
if [[ "$root" != "$app" ]]; then
  install -m 0644 "$root"/rudra_{app,server,workspace,agent_node}.py "$root/generate_rudra_icon.py" "$app/"
  cp -a "$root/ui" "$app/"
fi
python3 -m venv "$app/.venv"
"$app/.venv/bin/pip" install pillow qrcode
"$app/.venv/bin/python" "$app/generate_rudra_icon.py"
install -m 0644 "$root/deploy/rudra-ai.service" /etc/systemd/system/rudra-ai.service
systemctl daemon-reload
systemctl enable rudra-ai.service
systemctl restart rudra-ai.service
