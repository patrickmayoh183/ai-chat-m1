#!/usr/bin/env python3
"""Preserve this server's additional existing HTTPS site without exposing headers."""
import grp
import os
from pathlib import Path
import subprocess

source = Path("/root/ai-chat-m1/Caddyfile")
target = Path("/etc/ai-chat-m1/Caddyfile")
old = source.read_text()
marker = "pulse.ldjava.com {"
if old.count(marker) != 1:
    raise RuntimeError("Unexpected old site layout; inspect privately, do not overwrite")
extra = old[old.index(marker):]
current = target.read_text()
if marker not in current:
    candidate = target.with_suffix(".with-existing-sites")
    candidate.write_text(current.rstrip() + "\n\n# Preserve the pre-existing PulseOps site.\n" + extra)
    candidate.chmod(0o640)
    os.chown(str(candidate), 0, grp.getgrnam("caddy").gr_gid)
    checked = subprocess.run([
        "runuser", "-u", "caddy", "--", "env", "XDG_DATA_HOME=/var/lib/caddy",
        "XDG_CONFIG_HOME=/var/lib/caddy/config", "/usr/local/bin/caddy", "validate",
        "--config", str(candidate), "--adapter", "caddyfile"
    ], capture_output=True, text=True)
    if checked.returncode:
        log = Path("/root/ecs-migration-backup-20261020-212020/existing-site-validate.private.log")
        log.write_text(checked.stdout + checked.stderr)
        log.chmod(0o600)
        raise RuntimeError("Existing site validation failed; details in private server log")
    os.replace(str(candidate), str(target))
subprocess.run(["systemctl", "reload", "ai-chat-caddy"], check=True)
print("Preserved the complete pre-existing pulse.ldjava.com site and reloaded native Caddy.")
