#!/usr/bin/env python3
"""Outbound-only allowlisted task inbox, adapted from the private phone task bridge."""

import argparse
import contextlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}", re.ASCII)
COMMAND = re.compile(r"(DSH_PING|DSH_TASK) ([A-Za-z0-9_-]{1,64})( PDF_COUNT_TODAY)?", re.ASCII)
DOWNLOAD = Path.home() / "storage" / "downloads"
def count_today_pdfs(directory=DOWNLOAD, today=None):
    """Count direct, regular .pdf files using the phone's local modification date."""
    local_day = today if today is not None else datetime.now().astimezone().date()
    count = 0
    with os.scandir(directory) as entries:
        for entry in entries:
            if not entry.name.lower().endswith(".pdf"):
                continue
            try:
                if entry.is_file(follow_symlinks=False) and datetime.fromtimestamp(
                    entry.stat(follow_symlinks=False).st_mtime
                ).astimezone().date() == local_day:
                    count += 1
            except FileNotFoundError:
                # A file removed while counting is not part of the result.
                continue
    return count

def dispatch(body, directory):
    match = COMMAND.fullmatch(body) if isinstance(body, str) else None
    if not match:
        return None
    command, request, verb = match.groups()
    if command == "DSH_PING" and verb is None:
        return request, f"DSH_PONG {request}"
    if command == "DSH_TASK" and verb is not None and directory is not None:
        try:
            return request, f"DSH_RESULT {request} {count_today_pdfs(directory)}"
        except OSError:
            return request, f"DSH_ERROR {request} NO_ACCESS"
    return None


def gh(*args):
    cmd = ["gh", "api", "--hostname", "github.com", *args]
    result = subprocess.run(cmd, capture_output=True, encoding="utf-8", check=True, timeout=45)
    return json.loads(result.stdout)


def repo_is_private(metadata, repo):
    return isinstance(metadata, dict) and metadata.get("private") is True and (
        metadata.get("visibility") == "private" and
        str(metadata.get("full_name", "")).casefold() == repo.casefold()
    )


class GitHub:
    def __init__(self, repo, pr):
        self.repo = repo
        self.pr = pr
        self.path = f"repos/{repo}/issues/{pr}/comments"
        self.actor = gh("user")["id"]
        self.guard()
        gh(f"repos/{repo}/pulls/{pr}")

    def guard(self):
        if not repo_is_private(gh(f"repos/{self.repo}"), self.repo):
            raise PermissionError("Repository must remain private")

    def comments(self):
        self.guard()
        pages = gh("--paginate", "--slurp", self.path + "?per_page=100")
        return [entry for page in pages for entry in page]

    def reply(self, body):
        self.guard()
        gh("-X", "POST", self.path, "-f", f"body={body}")


def init_db(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS cursor_state (scope TEXT PRIMARY KEY, cursor INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS done (scope TEXT, request TEXT, PRIMARY KEY(scope, request));
    """)


def scan(db, service, scope, sender, directory=None):
    comments = sorted(service.comments(), key=lambda c: c["id"])
    row = db.execute("SELECT cursor FROM cursor_state WHERE scope=?", (scope,)).fetchone()
    if row is None:
        db.execute("INSERT INTO cursor_state VALUES (?,?)", (scope, max((c["id"] for c in comments), default=0)))
        db.commit()
        return
    cursor = row[0]
    replies = {c.get("body") for c in comments if (c.get("user") or {}).get("id") == service.actor}
    for comment in comments:
        cid = comment["id"]
        if cid <= cursor:
            continue
        author = (comment.get("user") or {}).get("id")
        created = comment.get("created_at")
        if author == sender and created and created == comment.get("updated_at"):
            result = dispatch(comment.get("body"), directory)
            if result:
                request, body = result
                done = db.execute("SELECT 1 FROM done WHERE scope=? AND request=?", (scope,request)).fetchone()
                previous = any(
                    isinstance(s, str) and (
                        s == f"DSH_PONG {request}" or s == f"DSH_ERROR {request} NO_ACCESS" or
                        (s.startswith(f"DSH_RESULT {request} ") and s[len(f"DSH_RESULT {request} "):].isascii()
                         and s[len(f"DSH_RESULT {request} "):].isdigit())
                    ) for s in replies
                )
                if not done and not previous:
                    service.reply(body)
                    replies.add(body)
                db.execute("INSERT OR IGNORE INTO done VALUES (?,?)", (scope,request))
        db.execute("UPDATE cursor_state SET cursor=? WHERE scope=?", (cid,scope))
        db.commit()
        cursor = cid


def fake_comment(cid, sender, body):
    now = datetime.now(timezone.utc).isoformat()
    return {"id":cid, "user":{"id":sender}, "body":body, "created_at":now, "updated_at":now}


class DemoService:
    actor = 999
    def __init__(self):
        self.inbox = []
        self.sent = []
    def comments(self):
        return list(self.inbox)
    def reply(self, body):
        self.sent.append(body)


def demo():
    svc = DemoService()
    svc.inbox.append(fake_comment(1, 123, "DSH_PING old"))
    with tempfile.TemporaryDirectory() as tmp, contextlib.closing(sqlite3.connect(":memory:")) as db:
        directory = Path(tmp)
        (directory / "sample.pdf").write_bytes(b"synthetic")
        init_db(db)
        scan(db, svc, "demo", 123, directory)
        svc.inbox.extend([
            fake_comment(2, 123, "DSH_PING fresh"), fake_comment(3, 456, "DSH_PING stranger"),
            fake_comment(4, 123, "DSH_PING fresh"), fake_comment(5, 123, "DSH_TASK files PDF_COUNT_TODAY"),
        ])
        scan(db, svc, "demo", 123, directory)
        scan(db, svc, "demo", 123, directory)
    print("\n".join(svc.sent))


def listen(args):
    import fcntl  # Termux/Linux live listener only; offline demo is cross-platform.
    if not REPO.fullmatch(args.repo) or args.pr < 1 or args.sender_id < 1:
        raise ValueError("Expected owner/repo and positive PR / sender IDs")
    if args.pdf_count and not DOWNLOAD.is_dir():
        raise FileNotFoundError("Termux Downloads access is unavailable")
    scope = f"{args.repo.casefold()}:{args.pr}:{args.sender_id}"
    os.umask(0o077)
    state = Path.home() / ".mobile-task-bridge"
    state.mkdir(mode=0o700, exist_ok=True)
    state.chmod(0o700)
    with (state / "listener.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        svc = GitHub(args.repo, args.pr)
        with contextlib.closing(sqlite3.connect(state / "state.sqlite3")) as db:
            init_db(db)
            while True:
                try:
                    scan(db, svc, scope, args.sender_id, DOWNLOAD if args.pdf_count else None)
                except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                    print(f"Poll failed ({type(exc).__name__}); no details logged.", file=sys.stderr, flush=True)
                    if args.once:
                        return 1
                if args.once:
                    return 0
                time.sleep(30)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("demo", help="Run offline with synthetic PR comments and files")
    live = sub.add_parser("listen")
    live.add_argument("--repo", required=True)
    live.add_argument("--pr", type=int, required=True)
    live.add_argument("--sender-id", type=int, required=True)
    live.add_argument("--pdf-count", action="store_true")
    live.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.mode == "demo":
        demo()
        return 0
    try:
        return listen(args)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"Cannot start ({type(exc).__name__}); check GitHub CLI, private repo, PR and local permissions.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
