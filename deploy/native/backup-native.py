#!/usr/bin/env python3
"""Create and restore-check an immediate private native deployment backup.

No scheduling, no changes to the live database, no plaintext credentials printed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import uuid


PG = "/usr/pgsql-18/bin/"
REQUIRED = {"users", "usage_log", "conversations", "conv_messages", "documents",
            "chunks", "rag_embedding_config"}


def postgres(command, **kwargs):
    return subprocess.run(["runuser", "-u", "postgres", "--"] + command,
                          check=True, **kwargs)


def query(database, sql):
    return postgres([PG + "psql", "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1",
                     "-d", database, "-c", sql], capture_output=True, text=True).stdout.strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", required=True)
    args = parser.parse_args()
    destination = Path(args.directory)
    if os.geteuid() != 0 or destination.parent != Path("/root") or not destination.name.startswith("ecs-native-backup-"):
        raise RuntimeError("Run as root with a new /root/ecs-native-backup-<unique-name>")
    os.umask(0o077)
    destination.mkdir(mode=0o700, exist_ok=False)
    archive = destination / "ragdb.dump"
    with archive.open("wb") as output:
        postgres([PG + "pg_dump", "--format=custom", "--dbname=ragdb"],
                 stdout=output, stderr=subprocess.PIPE)
    print("Native PostgreSQL custom-format snapshot exported", flush=True)

    temporary_database = "codex_restore_check_" + uuid.uuid4().hex[:12]
    created = False
    report = {"backup_time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
              "database": "ragdb", "restore_verified": False}
    try:
        postgres([PG + "createdb", "--template=template0", temporary_database],
                 capture_output=True)
        created = True
        # Pass the private archive through stdin: postgres cannot traverse /root.
        with archive.open("rb") as source:
            postgres([PG + "pg_restore", "--exit-on-error", "--no-owner", "--no-privileges",
                      "--dbname=" + temporary_database], stdin=source, capture_output=True)
        tables = set(query(temporary_database,
                           "SELECT tablename FROM pg_tables WHERE schemaname='public'").splitlines())
        if not REQUIRED.issubset(tables):
            raise RuntimeError("Restore missing expected application tables")
        extension = query(temporary_database, "SELECT extversion FROM pg_extension WHERE extname='vector'")
        if not extension:
            raise RuntimeError("Restored database is missing pgvector")
        report["restored_table_counts"] = {
            table: int(query(temporary_database, 'SELECT count(*) FROM "' + table + '"'))
            for table in sorted(REQUIRED)
        }
        report["pgvector_version"] = extension
        report["restore_verified"] = True
        print("Restore into a separate temporary database succeeded; seven application tables and pgvector verified",
              flush=True)
    finally:
        if created:
            postgres([PG + "dropdb", temporary_database], capture_output=True)
            print("Removed only the uniquely created restore-check database", flush=True)

    paths = ["etc/ai-chat-m1", "etc/systemd/system/ai-chat-ai.service",
             "etc/systemd/system/ai-chat-gateway.service", "etc/systemd/system/ai-chat-caddy.service",
             "var/lib/pgsql/18/data/ai-chat.conf", "var/lib/pgsql/18/data/pg_hba.conf",
             "var/lib/pgsql/18/data/postgresql.conf", "var/lib/caddy/caddy"]
    paths += [path for path in ("etc/pulseops", "etc/systemd/system/pulseops.service")
              if Path("/", path).exists()]
    with (destination / "config-archive.private.log").open("wb") as log:
        subprocess.run(["tar", "--acls", "--xattrs", "--numeric-owner", "-czf",
                        str(destination / "native-config-and-tls.tar.gz"), "-C", "/"] + paths,
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    with (destination / "config-archive.contents").open("wb") as output:
        subprocess.run(["tar", "-tzf", str(destination / "native-config-and-tls.tar.gz")],
                       stdout=output, stderr=subprocess.PIPE, check=True)
    (destination / "restore-verification.json").write_text(json.dumps(report, indent=2) + "\n")
    checksums = []
    for path in sorted(destination.iterdir()):
        if not path.is_file():
            continue
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        checksums.append(digest.hexdigest() + "  " + path.name)
    (destination / "SHA256SUMS").write_text("\n".join(checksums) + "\n")
    print("Private native deployment backup complete: " + str(destination), flush=True)


if __name__ == "__main__":
    main()
