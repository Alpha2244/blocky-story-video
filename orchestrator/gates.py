# Preview gates: post a preview comment on the GitHub issue and wait for "approve".
# Uses the gh CLI (available and authenticated in GitHub Actions).
from __future__ import annotations

import base64
import json
import os
import re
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


def _json_stream(text: str) -> list:
    """`gh api --paginate` prints one JSON array per page; join them all."""
    dec, i, out, text = json.JSONDecoder(), 0, [], text.strip()
    while i < len(text):
        obj, j = dec.raw_decode(text, i)
        out.extend(obj if isinstance(obj, list) else [obj])
        i = j
        while i < len(text) and text[i].isspace():
            i += 1
    return out


def _issue_comments(issue: int, after_id: int) -> list[dict]:
    r = _gh("api", f"repos/{_repo()}/issues/{issue}/comments", "--paginate")
    return [c for c in _json_stream(r.stdout) if int(c.get("id", 0)) > after_id]


def _repo() -> str:
    repo = os.environ.get("GITHUB_REPOSITORY")
    if repo:
        return repo
    r = _gh("repo", "view", "--json", "nameWithOwner")
    return json.loads(r.stdout)["nameWithOwner"]


APPROVE_RE = re.compile(r"^\W*(approve|approved|approve it|lgtm)\W*$", re.I)


def _is_human(c: dict) -> bool:
    user = c.get("user") or {}
    return user.get("type") != "Bot" and not str(user.get("login", "")).endswith("[bot]")


def is_approved(issue: int, after_id: int) -> bool:
    """True when a human comment newer than the preview (by comment id) says 'approve'."""
    return any(_is_human(c) and APPROVE_RE.match(c.get("body") or "") for c in _issue_comments(issue, after_id))


def wait_for_approval(issue: int, after_id: int, timeout_s: int = 0) -> None:
    poll = int(os.environ.get("GATE_POLL_SECONDS", "20"))
    t0 = time.time()
    deadline = t0 + timeout_s if timeout_s > 0 else None
    last_beat = t0
    while True:
        try:
            if is_approved(issue, after_id):
                print("[gate] approved", flush=True)
                return
            if time.time() - last_beat >= 300:  # heartbeat so the log shows the gate is alive
                last_beat = time.time()
                newer = [c for c in _issue_comments(issue, after_id) if _is_human(c)]
                last = (newer[-1].get("body") or "")[:30] if newer else "-"
                print(f"[gate] still waiting ({int((time.time() - t0) // 60)} min); {len(newer)} newer human comments, last: {last!r}", flush=True)
        except (subprocess.CalledProcessError, ValueError) as e:  # a hiccup must not kill a long wait
            print(f"[gate] poll error ({type(e).__name__}); retrying", flush=True)
        if deadline and time.time() > deadline:
            raise GateError("gate: approval timeout")
        time.sleep(poll)


def post_preview(title: str, body: str) -> int | None:
    """Post the preview comment; returns its id (later comments have bigger ids)."""
    issue = _issue_number()
    if not issue:
        print("[gate] no issue context; skipping preview comment", flush=True)
        return None
    body = (body or "")[: 60000 - len(title) - 20]
    r = subprocess.run(["gh", "api", "-X", "POST", f"repos/{_repo()}/issues/{issue}/comments", "--input", "-"],
                       input=json.dumps({"body": f"## {title}\n\n{body}"}), capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"could not post preview comment: {(r.stderr or r.stdout).strip()[:200]}")
    print(f"[gate] preview posted on issue #{issue}: {title}", flush=True)
    try:
        return int(json.loads(r.stdout)["id"])
    except (ValueError, KeyError):
        return None


def run_gate(stage: str, title: str, body: str, timeout_s: int = 0) -> None:
    """Post a preview and block until a human replies 'approve' (or timeout)."""
    cid = post_preview(title, body)
    issue = _issue_number()
    if not issue:
        print(f"[gate] {stage}: no issue context; auto-approving for local runs", flush=True)
        return
    if cid is None:
        cid = max([int(c.get("id", 0)) for c in _issue_comments(issue, 0)] or [0])
    print(f"[gate] {stage}: waiting for a reply of 'approve' on issue #{issue} (after comment {cid})", flush=True)
    wait_for_approval(issue, cid, timeout_s)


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
