#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
owner=$(id -un)
[[ $EUID != 0 && $owner =~ ^[a-zA-Z0-9_-]+$ && $PWD =~ ^/[a-zA-Z0-9_./-]+$ ]]
[[ $(git branch --show-current) == main && -z $(git status --porcelain -uno) ]]
box=fox-optimiser-monitor
mountpath() { sudo docker inspect -f "{{range .Mounts}}{{if eq .Destination \"$1\"}}{{.Source}}{{end}}{{end}}" "$box"; }
data=$(mountpath /data)
[[ $(mountpath /app) == "$PWD" && $data =~ ^/[a-zA-Z0-9_./-]+$ ]] || { echo 'Check /app and /data bind mounts'; exit 1; }
sudo docker exec "$box" python -c 'import pathlib; pathlib.Path("/data/update-request").touch()'
sudo install -o root -g root -m 755 local-monitor/update-monitor /usr/local/sbin/fox-monitor-update
sudo tee /etc/systemd/system/fox-monitor-update.service >/dev/null <<UNIT
[Unit]
Description=Check Fox Optimiser main and validate updates
After=docker.service network-online.target
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/fox-monitor-update $owner $PWD
TimeoutStartSec=12min
UNIT
sudo tee /etc/systemd/system/fox-monitor-update.timer >/dev/null <<'UNIT'
[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
AccuracySec=5s
[Install]
WantedBy=timers.target
UNIT
sudo tee /etc/systemd/system/fox-monitor-update.path >/dev/null <<UNIT
[Path]
PathChanged=$data/update-request
[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo docker restart "$box"
sudo systemctl enable --now fox-monitor-update.{timer,path}
sudo systemctl start fox-monitor-update.service
cat .fox-update-status
