#!/usr/bin/env python3
"""Back up this ECS deployment without stopping services or exposing secrets.

Run as root. Archives and command outputs may contain credentials and are private.
Nacos's external MySQL database is not included in the local files archive.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import time


def capture(command, destination, timeout=60, env=None):
    with open(str(destination), "wb") as output:
        result = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT,
                                timeout=timeout, env=env)
    if result.returncode:
        raise RuntimeError("Command failed (details in private backup): " + command[0])


def archive(destination, paths, excludes=()):
    existing = [str(p).lstrip("/") for p in paths if Path(p).exists()]
    command = ["tar", "--acls", "--xattrs", "--selinux", "--numeric-owner"]
    command += ["--exclude=" + item for item in excludes]
    command += ["-czf", str(destination), "-C", "/"] + existing
    capture(command, destination.with_suffix(destination.suffix + ".log"), timeout=300)
    capture(["tar", "-tzf", str(destination)],
            destination.with_suffix(destination.suffix + ".contents"), timeout=120)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise RuntimeError("Run as root")
    destination = Path(args.directory)
    if destination.parent != Path("/root") or not destination.name.startswith("ecs-migration-backup-"):
        raise RuntimeError("Backup must use /root/ecs-migration-backup-<unique-name>")
    os.umask(0o077)
    destination.mkdir(mode=0o700, exist_ok=False)
    report = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "archives": []}
    print("Private backup directory: " + str(destination), flush=True)

    commands = {
        "packages.txt": ["rpm", "-qa"],
        "systemd-units.txt": ["systemctl", "list-unit-files", "--no-pager"],
        "redis-unit.txt": ["systemctl", "cat", "redis"],
        "mounts.txt": ["findmnt"],
        "containers.txt": ["docker", "ps", "-a", "--no-trunc"],
        "docker-volumes.txt": ["docker", "volume", "ls"],
    }
    for filename, command in commands.items():
        capture(command, destination / filename)
    container_ids = subprocess.check_output(["docker", "ps", "-aq"], timeout=30).decode().split()
    if container_ids:
        capture(["docker", "inspect"] + container_ids, destination / "docker-inspect.private.json")

    archive(destination / "project-config.tar.gz", ["/root/ai-chat-m1", "/etc/docker",
            "/etc/systemd/system", "/etc/rc.d/rc.local", "/etc/redis.conf",
            "/usr/lib/systemd/system/redis.service"])
    report["archives"].append("project-config.tar.gz")
    print("Project and service configuration archive verified", flush=True)

    archive(destination / "caddy-volumes.tar.gz", [
        "/var/lib/docker/volumes/ai-chat-m1_caddy_data/_data",
        "/var/lib/docker/volumes/ai-chat-m1_caddy_config/_data"])
    report["archives"].append("caddy-volumes.tar.gz")
    capture(["docker", "cp", "ai-chat-m1-caddy-1:/usr/bin/caddy", str(destination / "caddy.bin")],
            destination / "caddy-copy.log")
    print("HTTPS certificate volumes and existing Caddy binary backed up", flush=True)

    archive(destination / "nacos-local.tar.gz", ["/opt/nacos"],
            excludes=("opt/nacos/logs", "opt/nacos/work"))
    report["archives"].append("nacos-local.tar.gz")
    report["nacos_note"] = ("Local installation/configuration/data captured online; logs/work excluded. "
                            "Not a transactional backup of embedded databases. External MySQL not included.")
    print("Nacos local installation/configuration archived (external MySQL not included)", flush=True)

    redis_config = {}
    for line in Path("/etc/redis.conf").read_text().splitlines():
        try:
            fields = shlex.split(line, comments=True)
        except ValueError:
            continue
        if len(fields) >= 2:
            redis_config[fields[0].lower()] = fields[1]
    env = os.environ.copy()
    if "requirepass" in redis_config:
        env["REDISCLI_AUTH"] = redis_config["requirepass"]
    redis_dump = destination / "redis-current.rdb"
    capture(["redis-cli", "-h", "127.0.0.1", "-p", redis_config.get("port", "6379"),
             "--rdb", str(redis_dump)], destination / "redis-backup.private.log", timeout=90, env=env)
    capture(["redis-check-rdb", str(redis_dump)], destination / "redis-check.log")
    archive(destination / "redis-files.tar.gz", [redis_config.get("dir", "/var/lib/redis")])
    report["archives"].append("redis-files.tar.gz")
    report["redis_snapshot_validated"] = True
    print("Live Redis snapshot exported and redis-check-rdb validation passed", flush=True)

    report["postgresql_note"] = ("Former RDS PostgreSQL was released with no provided recoverable backup. "
                                 "User authorized a new empty database; no original PostgreSQL data in this backup.")
    report["completed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    (destination / "backup-report.json").write_text(json.dumps(report, indent=2))
    checksums = []
    for path in sorted(destination.iterdir()):
        if not path.is_file():
            continue
        checksum = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(chunk)
        checksums.append(checksum.hexdigest() + "  " + path.name)
    (destination / "SHA256SUMS").write_text("\n".join(checksums) + "\n")
    print("Backup complete; checksums written, secrets not printed", flush=True)


if __name__ == "__main__":
    main()
