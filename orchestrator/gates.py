# Preview gates: post a preview comment on the GitHub issue and wait for "approve".
# Uses the gh CLI (available and authenticated in GitHub Actions).
from __future__ import annotations

import base64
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


# ---------------------------------------------------------------------------
# Preview images + saved story state live on a "previews" branch so they can be
# shown inside the issue comment BEFORE the long render starts.
# ---------------------------------------------------------------------------
PREVIEW_BRANCH = "previews"


def _api(method: str, path: str, payload: dict | None = None, raw: bool = False) -> subprocess.CompletedProcess:
    cmd = ["gh", "api", "-X", method, path]
    if raw:
        cmd += ["-H", "Accept: application/vnd.github.raw"]
    if payload is not None:
        cmd += ["--input", "-"]
    return subprocess.run(cmd, input=json.dumps(payload) if payload is not None else None, capture_output=True, text=True)


def _ensure_branch(repo: str) -> None:
    if _api("GET", f"repos/{repo}/git/ref/heads/{PREVIEW_BRANCH}").returncode == 0:
        return
    default = json.loads(_api("GET", f"repos/{repo}").stdout)["default_branch"]
    sha = json.loads(_api("GET", f"repos/{repo}/git/ref/heads/{default}").stdout)["object"]["sha"]
    _api("POST", f"repos/{repo}/git/refs", {"ref": f"refs/heads/{PREVIEW_BRANCH}", "sha": sha})


def publish_files(files: dict[str, str], prefix: str) -> dict[str, str]:
    """Upload local files to previews/<prefix>/<name>. Returns name -> github.com URL (best effort)."""
    repo = _repo()
    _ensure_branch(repo)
    urls: dict[str, str] = {}
    for name, local in files.items():
        if not os.path.exists(local):
            continue
        path = f"{prefix}/{name}"
        payload = {"message": f"preview: {path}", "branch": PREVIEW_BRANCH,
                   "content": base64.b64encode(open(local, "rb").read()).decode("ascii")}
        existing = _api("GET", f"repos/{repo}/contents/{path}?ref={PREVIEW_BRANCH}")
        if existing.returncode == 0:
            try:
                payload["sha"] = json.loads(existing.stdout)["sha"]
            except (ValueError, KeyError):
                pass
        if _api("PUT", f"repos/{repo}/contents/{path}", payload).returncode == 0:
            urls[name] = f"https://github.com/{repo}/blob/{PREVIEW_BRANCH}/{path}"
    return urls


def fetch_file(prefix: str, name: str, dest: str) -> bool:
    """Download previews/<prefix>/<name> into dest. False when it does not exist."""
    r = _api("GET", f"repos/{_repo()}/contents/{prefix}/{name}?ref={PREVIEW_BRANCH}", raw=True)
    if r.returncode != 0 or not r.stdout:
        return False
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        f.write(r.stdout)
    return True
