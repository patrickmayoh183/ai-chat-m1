#!/usr/bin/env python3
"""Configure a new native deployment; never restore or overwrite an existing DB.

Run with the deployment venv Python, as root, after dependencies/artifacts exist.
Credentials stay on the ECS in root-only systemd environment files.
"""
import argparse
import json
import os
from pathlib import Path
import pwd
import grp
import secrets
import shutil
import subprocess

from dotenv import dotenv_values


BASE = Path("/opt/ai-chat-m1")
CONFIG = Path("/etc/ai-chat-m1")
PGDATA = Path("/var/lib/pgsql/18/data")
BACKUP = Path("/root/ecs-migration-backup-20261020-212020")


def run(command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def write_private(path, content):
    # Never overwrite an existing environment containing an established DB password.
    with path.open("x", encoding="utf-8") as stream:
        stream.write(content)
    path.chmod(0o600)


def environment_text(values):
    for key, value in values.items():
        if any(char in str(value) for char in "\n\r\0"):
            raise RuntimeError("Multiline/NUL environment value rejected: " + key)
    return "".join(key + "=" + json.dumps(str(value), ensure_ascii=False) + "\n"
                   for key, value in values.items())


def postgres_sql(database, sql):
    result = subprocess.run(["runuser", "-u", "postgres", "--", "/usr/pgsql-18/bin/psql",
                             "-X", "-v", "ON_ERROR_STOP=1", "-d", database],
                            input=sql, text=True, capture_output=True)
    if result.returncode:
        # SQL may contain a password; keep all diagnostic details private.
        log = BACKUP / "postgres-bootstrap.private.log"
        log.write_text(result.stdout + result.stderr)
        log.chmod(0o600)
        raise RuntimeError("PostgreSQL bootstrap failed; inspect private server log")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--release", required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise RuntimeError("Run as root")
    os.umask(0o077)
    release = Path(args.release).resolve()
    if release.parent != BASE / "releases" or not (release / "backend-java/app.jar").is_file():
        raise RuntimeError("Invalid staged release")
    if not (BACKUP / "SHA256SUMS").is_file():
        raise RuntimeError("Validated pre-migration backup required")
    if (CONFIG / "ai.env").exists() or (CONFIG / "gateway.env").exists():
        raise RuntimeError("Environment files already exist; refusing to replace credentials")
    if (PGDATA / "PG_VERSION").exists():
        raise RuntimeError("An initialized PostgreSQL already exists; refusing to replace it")

    previous = dotenv_values("/root/ai-chat-m1/.env", interpolate=False)
    if not previous.get("OPENAI_API_KEY"):
        raise RuntimeError("Existing model credentials missing; no values printed")

    for user, home in (("ragapp", "/nonexistent"), ("caddy", "/var/lib/caddy")):
        try:
            pwd.getpwnam(user)
        except KeyError:
            run(["useradd", "--system", "--user-group", "--home-dir", home,
                 "--shell", "/sbin/nologin", user])
    CONFIG.mkdir(mode=0o750, exist_ok=True)
    CONFIG.chmod(0o750)
    os.chown(str(CONFIG), 0, grp.getgrnam("caddy").gr_gid)

    run(["/usr/pgsql-18/bin/postgresql-18-setup", "initdb"])
    native_conf = PGDATA / "ai-chat.conf"
    native_conf.write_text("""listen_addresses = '127.0.0.1'
port = 5432
max_connections = 50
shared_buffers = '64MB'
work_mem = '2MB'
maintenance_work_mem = '32MB'
autovacuum_work_mem = '16MB'
effective_cache_size = '256MB'
max_parallel_workers_per_gather = 0
max_wal_size = '512MB'
password_encryption = 'scram-sha-256'
""")
    pg_user = pwd.getpwnam("postgres")
    os.chown(str(native_conf), pg_user.pw_uid, pg_user.pw_gid)
    native_conf.chmod(0o600)
    with (PGDATA / "postgresql.conf").open("a") as stream:
        stream.write("\n# AI Chat native deployment\ninclude = 'ai-chat.conf'\n")
    hba = PGDATA / "pg_hba.conf"
    current_hba = hba.read_text()
    hba.write_text("# AI Chat: only this local database role uses password auth.\n"
                   "host ragdb ragapp 127.0.0.1/32 scram-sha-256\n" + current_hba)
    os.chown(str(hba), pg_user.pw_uid, pg_user.pw_gid)
    hba.chmod(0o600)
    run(["systemctl", "enable", "--now", "postgresql-18"])

    password = secrets.token_urlsafe(36)
    # Keep a root-only recovery record before any SQL changes. A failed bootstrap
    # must be repaired in place, never by deleting an initialized data directory.
    write_private(BACKUP / "native-db-bootstrap.private.json", json.dumps({
        "database": "ragdb", "username": "ragapp", "password": password,
        "recovery_note": "Repair in place using this credential; never delete PGDATA to retry."
    }, indent=2) + "\n")
    # token_urlsafe contains no SQL quotes or URI-reserved password characters.
    postgres_sql("postgres", "CREATE ROLE ragapp LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                 "PASSWORD '" + password + "';\nCREATE DATABASE ragdb OWNER ragapp;\n")
    postgres_sql("ragdb", "CREATE EXTENSION IF NOT EXISTS vector;\n")

    ai = {key: previous[key] for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL",
          "EMBEDDING_API_KEY", "EMBEDDING_BASE_URL", "RERANK_PROVIDER", "CONDENSE_QUERY")
          if previous.get(key) is not None}
    ai.update({"MODEL_NAME": "qwen3.8-27b", "QWEN_ENABLE_THINKING": "false",
               "EMBEDDING_MODEL": "qwen3.7-text-embedding-flash", "EMBEDDING_DIM": "1024",
               "EMBED_BATCH": "20", "DATABASE_URL":
               "postgresql://ragapp:" + password + "@127.0.0.1:5432/ragdb"})
    gateway = {"SPRING_DATASOURCE_URL": "jdbc:postgresql://127.0.0.1:5432/ragdb",
               "SPRING_DATASOURCE_USERNAME": "ragapp", "SPRING_DATASOURCE_PASSWORD": password,
               "JWT_SECRET": secrets.token_urlsafe(48), "DAILY_LIMIT": previous.get("DAILY_LIMIT") or "50",
               "AI_BASE_URL": "http://127.0.0.1:8000",
               "SPRING_DATASOURCE_HIKARI_MAXIMUM_POOL_SIZE": "5",
               "SPRING_DATASOURCE_HIKARI_MINIMUM_IDLE": "1",
               "SPRING_DATASOURCE_HIKARI_CONNECTION_TIMEOUT": "10000",
               "SPRING_SERVLET_MULTIPART_MAX_FILE_SIZE": "20MB",
               "SPRING_SERVLET_MULTIPART_MAX_REQUEST_SIZE": "20MB"}
    write_private(CONFIG / "ai.env", environment_text(ai))
    write_private(CONFIG / "gateway.env", environment_text(gateway))

    templates = release / "deploy/native"
    for name in ("ai-chat-ai.service", "ai-chat-gateway.service", "ai-chat-caddy.service"):
        target = Path("/etc/systemd/system") / name
        if target.exists():
            raise RuntimeError("Native unit unexpectedly already exists: " + name)
        shutil.copyfile(str(templates / name), str(target))
        target.chmod(0o644)
    shutil.copyfile(str(templates / "Caddyfile"), str(CONFIG / "Caddyfile"))
    (CONFIG / "Caddyfile").chmod(0o640)
    os.chown(str(CONFIG / "Caddyfile"), 0, grp.getgrnam("caddy").gr_gid)
    caddy_binary = Path("/usr/local/bin/caddy")
    if caddy_binary.exists():
        raise RuntimeError("Caddy binary already exists; refusing to overwrite")
    shutil.copyfile(str(BACKUP / "caddy.bin"), str(caddy_binary))
    caddy_binary.chmod(0o755)
    caddy_home = Path("/var/lib/caddy")
    caddy_home.mkdir(mode=0o700, exist_ok=True)
    caddy_user = pwd.getpwnam("caddy")
    os.chown(str(caddy_home), caddy_user.pw_uid, caddy_user.pw_gid)
    if (BASE / "current").exists() or (BASE / "current").is_symlink():
        raise RuntimeError("Current release already exists; refusing to replace it")
    (BASE / "current").symlink_to(release)
    run(["systemctl", "daemon-reload"])
    run(["systemd-analyze", "verify", "/etc/systemd/system/ai-chat-ai.service",
         "/etc/systemd/system/ai-chat-gateway.service", "/etc/systemd/system/ai-chat-caddy.service"])
    print("Native PostgreSQL initialized with an empty ragdb and pgvector.")
    print("Private application environment and systemd units installed; application services not started.")
    print("Existing Docker, Nacos, Redis and MySQL services unchanged.")


if __name__ == "__main__":
    main()
