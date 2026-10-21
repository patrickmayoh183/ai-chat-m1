#!/usr/bin/env python3
"""Read-only journal summary. Never prints raw log messages or credentials."""
import argparse
import json
import re
import subprocess
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--since-epoch", type=int, required=True)
    parser.add_argument("--pid", type=int, required=True)
    args = parser.parse_args()
    if args.since_epoch <= 0 or args.pid <= 0 or args.since_epoch > time.time():
        raise ValueError("Invalid journal time window or process ID")
    result = subprocess.run([
        "journalctl", "--unit=ai-chat-gateway.service", "--no-pager", "--output=json",
        "--since=@" + str(args.since_epoch), "_PID=" + str(args.pid),
    ], check=True, capture_output=True, text=True)
    patterns = {
        "access_denied_message_hits": r"AccessDeniedException|AuthorizationDeniedException|Access Denied",
        "already_committed_message_hits": r"response (?:is )?already committed",
        "servlet_exception_message_hits": r"ServletException|Servlet\.service\(\).*threw exception",
        "transport_error_message_hits": r"ClientAbortException|Broken pipe|Connection reset|chunked transfer encoding",
        "error_level_message_hits": r"\bERROR\b",
    }
    counts = {key: 0 for key in patterns}
    records = 0
    for line in result.stdout.splitlines():
        entry = json.loads(line)
        message = entry.get("MESSAGE", "")
        if not isinstance(message, str):
            message = ""
        records += 1
        for key, pattern in patterns.items():
            counts[key] += bool(re.search(pattern, message, re.IGNORECASE))
    print(json.dumps({
        "unit": "ai-chat-gateway.service", "pid": args.pid,
        "since_epoch": args.since_epoch, "until_epoch": int(time.time()),
        "journal_records_scanned": records, **counts,
    }, sort_keys=True))


if __name__ == "__main__":
    main()
