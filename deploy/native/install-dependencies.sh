#!/usr/bin/env bash
set -euo pipefail

BACKUP=/root/ecs-migration-backup-20261020-212020
test "$(id -u)" -eq 0
test -f "$BACKUP/SHA256SUMS"
test -f "$BACKUP/redis-current.rdb"
test -f "$BACKUP/caddy.bin"

# Keep the system Python and the existing Java/Nacos/Redis installations intact.
if ! rpm -q python3.11 python3.11-pip >/dev/null 2>&1; then
    dnf -y --disablerepo='pgdg*' install python3.11 python3.11-pip
fi

if ! rpm -q pgdg-redhat-repo >/dev/null 2>&1; then
    repo_rpm="$BACKUP/pgdg-redhat-repo-latest.noarch.rpm"
    curl --fail --location --retry 2 --connect-timeout 15 --max-time 120 \
        https://download.postgresql.org/pub/repos/yum/reporpms/EL-8-x86_64/pgdg-redhat-repo-latest.noarch.rpm \
        --output "$repo_rpm"
    rpm -Uvh "$repo_rpm"
fi

# Alibaba Linux reports releasever=3; PGDG packages target its EL8 ABI.
# Only this newly added PGDG repository is adjusted, never the host's repositories.
sed -i 's/\$releasever/8/g' /etc/yum.repos.d/pgdg-redhat-all.repo
# This HTTPS mirror was checked from the Beijing ECS; PGDG signature checks stay enabled.
sed -i 's#https://download.postgresql.org/pub#https://mirrors.aliyun.com/postgresql#g' \
    /etc/yum.repos.d/pgdg-redhat-all.repo
dnf -y --disablerepo='pgdg*' --enablerepo=pgdg18 --enablerepo=pgdg-common \
    install postgresql18-server pgvector_18

/usr/bin/python3.11 --version
/usr/pgsql-18/bin/postgres --version
rpm -q pgvector_18
printf '%s\n' 'Native runtime packages installed; application services unchanged.'
