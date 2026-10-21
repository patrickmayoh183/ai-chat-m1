#!/usr/bin/env bash
set -euo pipefail

source_data=/var/lib/docker/volumes/ai-chat-m1_caddy_data/_data/caddy
target_data=/var/lib/caddy/caddy
test -d "$source_data"
test -f /root/ecs-migration-backup-20261020-212020/SHA256SUMS
systemctl is-active --quiet ai-chat-ai ai-chat-gateway postgresql-18
curl --fail --silent --show-error --max-time 10 http://127.0.0.1:8000/api/health >/dev/null

rollback() {
    systemctl disable --now ai-chat-caddy || true
    docker start ai-chat-m1-caddy-1 || true
    printf '%s\n' 'HTTPS cutover failed; restored the old HTTPS entry. Inspect native service logs.' >&2
}

docker stop ai-chat-m1-caddy-1
trap rollback ERR
install -d -m 0700 -o caddy -g caddy "$target_data"
cp -a "$source_data/." "$target_data/"
chown -R caddy:caddy "$target_data"
runuser -u caddy -- env XDG_DATA_HOME=/var/lib/caddy XDG_CONFIG_HOME=/var/lib/caddy/config \
    /usr/local/bin/caddy validate --config /etc/ai-chat-m1/Caddyfile --adapter caddyfile
systemctl enable --now ai-chat-caddy
curl --fail --silent --show-error --max-time 15 \
    --resolve assistant.ai.ldjava.com:443:127.0.0.1 https://assistant.ai.ldjava.com/ >/dev/null
trap - ERR
printf '%s\n' 'Native HTTPS entry is healthy and reused the existing certificate data.'
