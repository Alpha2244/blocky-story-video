# Preview gates: post a preview comment on the GitHub issue and wait for "approve".
# Uses the gh CLI (available and authenticated in GitHub Actions).
from __future__ import annotations

import json
import os
import subprocess
import time


class GateError(RuntimeError):
    pass


def _gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], check=check, capture_output=True, text=True)


def _issue_number() -> int | None:
    for var in ("GATE_ISSUE_NUMBER", "ISSUE_NUMBER"):
        if os.environ.get(var):
            return int(os.environ[var])
    # GitHub Actions issue events carry the number in the event payload.
    path = os.environ.get("GITHUB_EVENT_PATH")
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                event = json.load(f)
            num = (event.get("issue") or event.get("pull_request") or {}).get("number")
            if num:
                return int(num)
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    return None


def _issue_comments(issue: int, since_iso: str) -> list[dict]:
    r = _gh("api", f"repos/{_repo()}/issues/{issue}/comments", "--paginate")
    return [c for c in json.loads(r.stdout) if c.get("created_at", "") > since_iso]


def _repo() -> str:
    repo = os.environ.get("GITHUB_REPOSITORY")
    if repo:
        return repo
    r = _gh("repo", "view", "--json", "nameWithOwner")
    return json.loads(r.stdout)["nameWithOwner"]


def is_approved(issue: int, since_iso: str) -> bool:
    """True when a human (non-bot) comment says 'approve' after since_iso."""
    for c in _issue_comments(issue, since_iso):
        user = (c.get("user") or {}).get("type", "")
        login = (c.get("user") or {}).get("login", "")
        if user == "Bot" or login.endswith("[bot]"):
            continue
        if c.get("body", "").strip().lower() == "approve":
            return True
    return False


def wait_for_approval(issue: int, since_iso: str, timeout_s: int = 0) -> None:
    poll = int(os.environ.get("GATE_POLL_SECONDS", "20"))
    deadline = time.time() + timeout_s if timeout_s > 0 else None
    while True:
        if is_approved(issue, since_iso):
            print("[gate] approved", flush=True)
            return
        if deadline and time.time() > deadline:
            raise GateError("gate: approval timeout")
        time.sleep(poll)


def post_preview(title: str, body: str) -> None:
    issue = _issue_number()
    if not issue:
        print("[gate] no issue context; skipping preview comment", flush=True)
        return
    body = (body or "")[: 60000 - len(title) - 20]
    _gh("issue", "comment", str(issue), "--repo", _repo(), "--body", f"## {title}\n\n{body}")
    print(f"[gate] preview posted on issue #{issue}: {title}", flush=True)


def run_gate(stage: str, title: str, body: str, timeout_s: int = 0) -> None:
    """Post a preview and block until a human replies 'approve' (or timeout)."""
    post_preview(title, body)
    issue = _issue_number()
    if not issue:
        print(f"[gate] {stage}: no issue context; auto-approving for local runs", flush=True)
        return
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    print(f"[gate] {stage}: waiting for a reply of 'approve' on issue #{issue}", flush=True)
    wait_for_approval(issue, started, timeout_s)
