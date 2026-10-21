#!/usr/bin/env bash
# One-time, explicitly approved removal for the reviewed ECS deployment.
# Keeps Docker images, volumes, application files, and all native service data.
set -euo pipefail
umask 077

[[ ${EUID} -eq 0 ]] || { echo 'Run as root.' >&2; exit 1; }
[[ $# -eq 2 ]] || { echo 'Usage: remove-docker.sh PRE_BACKUP NATIVE_BACKUP' >&2; exit 1; }
for backup in "$1" "$2"; do
    [[ -d "$backup" && -s "$backup/SHA256SUMS" ]] || exit 1
    (cd "$backup" && sha256sum --check --status SHA256SUMS)
done
[[ -s "$2/restore-verification.json" && -s "$2/ragdb.dump" ]] || exit 1

services=(postgresql-18 ai-chat-ai ai-chat-gateway ai-chat-caddy pulseops redis)
for service in "${services[@]}"; do systemctl is-active --quiet "$service"; done
for domain in assistant.ai.ldjava.com pulse.ldjava.com; do
    [[ $(curl --silent --show-error --max-time 20 --output /dev/null --write-out '%{http_code}' "https://$domain/") == 200 ]]
done
[[ $(timeout 15 ctr namespaces list -q) == moby ]] || {
    echo 'Unexpected containerd namespace; refusing removal.' >&2; exit 1;
}
containers=$(docker ps --format '{{.Names}}')
while IFS= read -r container; do
    case "$container" in
        ai-chat-m1-web-1|ai-chat-m1-gateway-1|ai-chat-m1-ai-1|ai-chat-m1-caddy-1|'') ;;
        *) echo 'Unexpected running container; refusing removal.' >&2; exit 1 ;;
    esac
done <<< "$containers"
case $(systemctl show pulseops.service -p Wants -p Requires -p After) in
    *docker.*) echo 'PulseOps still depends on Docker; refusing removal.' >&2; exit 1 ;;
esac

docker stop ai-chat-m1-web-1
systemctl disable --now docker.service docker.socket containerd.service
dnf --disablerepo='*' --setopt=clean_requirements_on_remove=False -y remove \
    docker-ce docker-ce-cli docker-ce-rootless-extras containerd.io \
    docker-buildx-plugin docker-compose-plugin

for package in docker-ce docker-ce-cli docker-ce-rootless-extras containerd.io docker-buildx-plugin docker-compose-plugin; do
    if rpm -q "$package" >/dev/null 2>&1; then
        echo "Package still installed: $package" >&2; exit 1
    fi
done
for service in "${services[@]}"; do systemctl is-active --quiet "$service"; done
for domain in assistant.ai.ldjava.com pulse.ldjava.com; do
    [[ $(curl --silent --show-error --max-time 20 --output /dev/null --write-out '%{http_code}' "https://$domain/") == 200 ]]
done
[[ -d /var/lib/docker/volumes/ai-chat-m1_caddy_data && -d /var/lib/docker/volumes/ai-chat-m1_caddy_config ]]
echo 'Docker packages removed; native services and both HTTPS sites healthy; old Docker data retained.'
