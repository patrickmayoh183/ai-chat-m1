#!/usr/bin/env python3
"""Detach the existing PulseOps native service from the Docker bridge.

Run as root with Python 3.11. Only the address, Docker ordering dependencies,
and the matching Caddy upstream change. Secrets are never printed.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time


BACKUP = Path("/root/ecs-migration-backup-20261020-212020/pulseops-pre-change")
ENV = Path("/etc/pulseops/pulseops.env")
UNIT = Path("/etc/systemd/system/pulseops.service")
CADDY = Path("/etc/ai-chat-m1/Caddyfile")
FILES = (ENV, UNIT, CADDY)


def command(args, *, timeout=45):
    result = subprocess.run(args, capture_output=True, timeout=timeout)
    with (BACKUP / "operations.private.log").open("ab") as log:
        log.write(("COMMAND " + args[0] + "\n").encode())
        log.write(result.stdout + result.stderr + b"\n")
    if result.returncode:
        raise RuntimeError("Command failed; inspect private operations log")
    return result.stdout.decode(errors="replace").strip()


def state():
    output = subprocess.run(
        ["systemctl", "show", "pulseops.service", "--property=UnitFileState",
         "--property=ActiveState", "--property=FragmentPath", "--property=DropInPaths",
         "--property=Wants", "--property=After", "--property=Requires"],
        capture_output=True, check=True, text=True, timeout=15,
    ).stdout
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


def atomic_replace(path, content):
    original = path.stat()
    fd, name = tempfile.mkstemp(prefix=".pulseops-migration-", dir=str(path.parent))
    temporary = Path(name)
    try:
        os.fchmod(fd, stat.S_IMODE(original.st_mode))
        os.fchown(fd, original.st_uid, original.st_gid)
        for attribute in os.listxattr(path):
            os.setxattr(temporary, attribute, os.getxattr(path, attribute))
        with os.fdopen(fd, "wb") as stream:
            fd = None
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(str(temporary), str(path))
    finally:
        if fd is not None:
            os.close(fd)
        if temporary.exists():
            temporary.unlink()


def patched_unit(content):
    section = None
    changed = {"Wants": 0, "After": 0}
    result = []
    for line in content.decode("utf-8").splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1]
        match = re.match(r"^(\s*)(Wants|After)(\s*=\s*)(.*?)(\r?\n)?$", line)
        if section == "Unit" and match:
            tokens = match[4].split()
            if "docker.service" in tokens:
                if "\\" in match[4]:
                    raise RuntimeError("Multiline dependency requires manual review")
                tokens = [token for token in tokens if token != "docker.service"]
                line = match[1] + match[2] + match[3] + " ".join(tokens) + (match[5] or "")
                changed[match[2]] += 1
        result.append(line)
    if changed != {"Wants": 1, "After": 1}:
        raise RuntimeError("Unexpected Docker dependency structure")
    return "".join(result).encode("utf-8")


def patched_caddy(content):
    lines = content.splitlines(keepends=True)
    sites = [i for i, line in enumerate(lines)
             if re.match(rb"^[ \t]*pulse\.ldjava\.com[ \t]*\{[ \t]*\r?\n?$", line)]
    upstreams = [i for i, line in enumerate(lines)
                 if re.match(rb"^[ \t]*reverse_proxy[ \t]+172\.19\.0\.1:18080\b", line)]
    if len(sites) != 1 or len(upstreams) != 1 or upstreams[0] <= sites[0]:
        raise RuntimeError("Expected one PulseOps site and one old upstream")
    for line in lines[sites[0] + 1:upstreams[0]]:
        if re.match(rb"^[A-Za-z0-9.-]+\.[A-Za-z]+[ \t]*\{", line):
            raise RuntimeError("Upstream does not belong to expected PulseOps site")
    lines[upstreams[0]] = lines[upstreams[0]].replace(b"172.19.0.1:18080", b"127.0.0.1:18080", 1)
    updated = b"".join(lines)
    if updated.split(b"pulse.ldjava.com", 1)[0] != content.split(b"pulse.ldjava.com", 1)[0]:
        raise RuntimeError("Assistant site would change")
    return updated


def http_status(url, *, host=None, timeout=10):
    args = ["curl", "--noproxy", "*", "--silent", "--show-error", "--max-time", str(timeout),
            "--output", "/dev/null", "--write-out", "%{http_code}"]
    if host:
        args += ["--resolve", host + ":443:127.0.0.1"]
    result = subprocess.run(args + [url], capture_output=True, timeout=timeout + 3)
    return result.stdout.decode(errors="replace").strip() if not result.returncode else "connection_failed"


def listeners():
    output = subprocess.run(["ss", "-lntp"], capture_output=True, text=True, check=True, timeout=10).stdout
    return [line for line in output.splitlines() if re.search(r":18080\s", line)]


def main():
    if os.geteuid() != 0:
        raise RuntimeError("Run as root")
    os.umask(0o077)
    if not (BACKUP.parent / "SHA256SUMS").is_file():
        raise RuntimeError("Original validated ECS backup required")
    before = state()
    if before.get("FragmentPath") != str(UNIT) or before.get("DropInPaths"):
        raise RuntimeError("Unexpected PulseOps unit location or drop-ins")
    if before.get("ActiveState") != "active" or before.get("UnitFileState") != "enabled":
        raise RuntimeError("PulseOps must initially be active and enabled")
    originals = {}
    for path in FILES:
        if path.is_symlink() or not path.is_file():
            raise RuntimeError("Expected regular configuration file: " + str(path))
        originals[path] = path.read_bytes()
    environment, count = re.subn(rb"(?m)^SERVER_ADDRESS=172\.19\.0\.1(?=\r?$)",
                                 b"SERVER_ADDRESS=127.0.0.1", originals[ENV])
    if count != 1 or not re.search(rb"(?m)^SERVER_PORT=18080\r?$", environment):
        raise RuntimeError("Unexpected PulseOps address or port configuration")
    updates = {ENV: environment, UNIT: patched_unit(originals[UNIT]),
               CADDY: patched_caddy(originals[CADDY])}
    BACKUP.mkdir(mode=0o700, exist_ok=False)
    metadata = {"before": before, "files": {}, "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    for path in FILES:
        backup = BACKUP / path.name
        shutil.copy2(str(path), str(backup))
        backup.chmod(0o600)
        s = path.stat()
        metadata["files"][str(path)] = {"backup": str(backup), "uid": s.st_uid, "gid": s.st_gid,
                                      "mode": oct(stat.S_IMODE(s.st_mode)),
                                      "sha256": hashlib.sha256(originals[path]).hexdigest()}
        if hashlib.sha256(backup.read_bytes()).hexdigest() != metadata["files"][str(path)]["sha256"]:
            raise RuntimeError("Private backup integrity verification failed")
    (BACKUP / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    touched = False
    restarted = False
    caddy_reloaded = False
    try:
        touched = True
        for path, content in updates.items():
            if path.read_bytes() != originals[path]:
                raise RuntimeError("Configuration changed concurrently")
            atomic_replace(path, content)
        command(["systemd-analyze", "verify", str(UNIT)])
        command(["runuser", "-u", "caddy", "--", "env", "XDG_DATA_HOME=/var/lib/caddy",
                 "XDG_CONFIG_HOME=/var/lib/caddy/config", "/usr/local/bin/caddy", "validate",
                 "--config", str(CADDY), "--adapter", "caddyfile"])
        command(["systemctl", "daemon-reload"])
        restarted = True
        command(["systemctl", "restart", "pulseops.service"], timeout=55)
        deadline = time.monotonic() + 45
        local = "not_ready"
        while time.monotonic() < deadline:
            local = http_status("http://127.0.0.1:18080/", timeout=3)
            if local == "200":
                break
            time.sleep(1)
        if local != "200":
            raise RuntimeError("PulseOps did not become ready on loopback")
        bound = listeners()
        if not bound or any("127.0.0.1]:18080" not in x and "127.0.0.1:18080" not in x for x in bound):
            raise RuntimeError("PulseOps listener is not exclusively loopback")
        caddy_reloaded = True
        command(["systemctl", "reload", "ai-chat-caddy.service"], timeout=30)
        pulse = http_status("https://pulse.ldjava.com/", host="pulse.ldjava.com", timeout=15)
        assistant = http_status("https://assistant.ai.ldjava.com/", host="assistant.ai.ldjava.com", timeout=15)
        after = state()
        if (pulse, assistant) != ("200", "200") or after.get("ActiveState") != "active":
            raise RuntimeError("HTTPS or PulseOps active-state verification failed")
        if after.get("UnitFileState") != before["UnitFileState"]:
            raise RuntimeError("PulseOps enablement changed unexpectedly")
        if "docker.service" in after.get("Wants", "").split() or "docker.service" in after.get("After", "").split():
            raise RuntimeError("Docker service dependency remains")
        report = {"passed": True, "backup": str(BACKUP), "state": after,
                  "listeners": bound, "local_http": local, "pulse_https": pulse,
                  "assistant_https": assistant}
        (BACKUP / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False))
    except Exception:
        rollback = {"attempted": touched, "passed": False}
        if touched:
            try:
                for path, content in originals.items():
                    atomic_replace(path, content)
                command(["systemctl", "daemon-reload"])
                if restarted:
                    command(["systemctl", "restart", "pulseops.service"], timeout=55)
                if caddy_reloaded:
                    command(["systemctl", "reload", "ai-chat-caddy.service"], timeout=30)
                rollback["passed"] = True
                rollback["state"] = state()
            except Exception:
                pass
        print(json.dumps({"passed": False, "backup": str(BACKUP), "rollback": rollback,
                          "details": "Inspect root-only operations.private.log; no credentials printed"}))
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print(json.dumps({"passed": False, "error": "Preflight failed; no secret values printed"}))
        sys.exit(1)
