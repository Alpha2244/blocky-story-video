# Parse the GitHub event into project / idea / feedback outputs for the workflow.
# Issue body:  idea: a lantern festival goes wrong
# Comment:     run: a lantern festival goes wrong     (new video)
#              feedback: make the ending happier      (edit + re-run)
import json
import os
import re
import subprocess


def slug(text: str, fallback: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return (s or fallback)[:40]


def original_idea(event: dict) -> str:
    """Idea of the video this feedback is about: latest human 'run:' comment, else the issue's 'idea:' text."""
    issue = event.get("issue", {})
    try:
        r = subprocess.run(
            ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/issues/{issue.get('number')}/comments", "--paginate",
             "--jq", ".[] | {body: .body, bot: (.user.type == \"Bot\")}"],
            capture_output=True, text=True, timeout=60)
        found = ""
        for line in r.stdout.splitlines():
            try:
                c = json.loads(line)
            except json.JSONDecodeError:
                continue
            m = re.search(r"run:\s*(.+)", c.get("body") or "", re.I)
            if m and not c.get("bot"):
                found = m.group(1).strip()
        if found:
            return found
    except Exception:
        pass
    body = issue.get("body") or ""
    m = re.search(r"idea:\s*(.+)", body, re.I)
    return (m.group(1) if m else body).strip()


def main() -> None:
    out = os.environ.get("GITHUB_OUTPUT", "")
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    with open(os.environ.get("GITHUB_EVENT_PATH", ""), encoding="utf-8") as f:
        event = json.load(f)

    project, idea, feedback, rebuild = "", "", "", "0"
    if event_name == "issues":
        issue = event.get("issue", {})
        body = issue.get("body") or ""
        m = re.search(r"idea:\s*(.+)", body, re.I)
        idea = (m.group(1) if m else body).strip()
        project = slug(issue.get("title") or idea or "video", "video")
    elif event_name == "issue_comment":
        issue = event.get("issue", {})
        body = event.get("comment", {}).get("body") or ""
        m = re.search(r"run:\s*(.+)", body, re.I)
        if not m and body.strip().lower().startswith("rebuild"):
            rebuild = "1"  # reuse the saved story/cast (no Gemini call), re-apply fixes, make a new preview
            idea = original_idea(event)
            project = slug(f"{issue.get('number')}-{idea}", f"issue-{issue.get('number')}")
        elif m:
            idea = m.group(1).strip()
            project = slug(f"{issue.get('number')}-{idea}", f"issue-{issue.get('number')}")
        else:
            m = re.search(r"feedback:\s*(.+)", body, re.I | re.S)
            if m:
                feedback = m.group(1).strip()
                idea = original_idea(event)
            else:  # plain "approve" comments are handled by the gate loop itself
                feedback = ""
            project = slug(f"{issue.get('number')}-{idea}", f"issue-{issue.get('number')}")
    else:
        project = "local-run"

    lines = [f"project={project}", f"idea={idea}", f"feedback={feedback}", f"rebuild={rebuild}", f"event={event_name}"]
    print("\n".join(lines))
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
