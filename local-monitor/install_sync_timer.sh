#!/usr/bin/env bash
# Install fixed, root-owned host files; no root execution from mutable checkout.
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ ! -d /run/systemd/system ]] || ! command -v systemctl >/dev/null || ! command -v flock >/dev/null; then
  echo 'Daily sync installer requires systemd and flock; manual refresh remains available.' >&2
  exit 1
fi
sudo -v
sudo install -o root -g root -m 0755 "$here/sync_octopus.sh" /usr/local/sbin/fox-optimiser-sync
sudo install -o root -g root -m 0644 "$here/fox-optimiser-sync.service" /etc/systemd/system/fox-optimiser-sync.service
sudo install -o root -g root -m 0644 "$here/fox-optimiser-sync.timer" /etc/systemd/system/fox-optimiser-sync.timer
sudo systemctl daemon-reload
sudo systemctl enable --now fox-optimiser-sync.timer
sudo systemctl restart fox-optimiser-sync.timer
sudo systemctl list-timers --all --no-pager fox-optimiser-sync.timer
