#!/usr/bin/env bash
# Independent from supplier sync. Coordinates stay on this host.
set -euo pipefail
[[ $# == 2 && $1 =~ ^-?[0-9]+([.][0-9]+)?$ && $2 =~ ^-?[0-9]+([.][0-9]+)?$ ]] || {
    echo 'Usage: bash install_solar_timer.sh LAT LON' >&2
    exit 2
}
docker_bin=$(command -v docker)
[[ "$docker_bin" == /usr/bin/docker || "$docker_bin" == /usr/local/bin/docker ]]
sudo -v
sudo tee /etc/systemd/system/fox-solar.service >/dev/null <<EOF
[Unit]
Description=Fox Optimiser solar forecast
Wants=network-online.target
After=network-online.target docker.service

[Service]
Type=oneshot
ExecStart=$docker_bin exec fox-optimiser-monitor python /app/local-monitor/solar_daily.py $1 $2
TimeoutStartSec=4min
EOF
sudo tee /etc/systemd/system/fox-solar.timer >/dev/null <<'EOF'
[Unit]
Description=Hourly solar forecast in London time

[Timer]
OnCalendar=*-*-* *:00:00 Europe/London
Persistent=true

[Install]
WantedBy=timers.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable fox-solar.timer
sudo systemctl restart fox-solar.timer
sudo systemctl list-timers --all --no-pager fox-solar.timer
sudo systemctl start fox-solar.service || {
    sudo journalctl -u fox-solar.service -n 16 --no-pager
    exit 1
}
sudo journalctl -u fox-solar.service -n 9 --no-pager
