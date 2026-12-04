# Parse the GitHub event into project / idea / feedback outputs for the workflow.
# Issue body:  idea: a lantern festival goes wrong
# Comment:     run: a lantern festival goes wrong     (new video)
#              feedback: make the ending happier      (edit + re-run)
import json
import os
import re


def slug(text: str, fallback: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return (s or fallback)[:40]


def main() -> None:
    out = os.environ.get("GITHUB_OUTPUT", "")
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    with open(os.environ.get("GITHUB_EVENT_PATH", ""), encoding="utf-8") as f:
        event = json.load(f)

    project, idea, feedback = "", "", ""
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
        if m:
            idea = m.group(1).strip()
            project = slug(f"{issue.get('number')}-{idea}", f"issue-{issue.get('number')}")
        else:
            m = re.search(r"feedback:\s*(.+)", body, re.I | re.S)
            if m:
                feedback = m.group(1).strip()
            else:  # plain "approve" comments are handled by the gate loop itself
                feedback = ""
            project = slug(f"issue-{issue.get('number')}", "video")
    else:
        project = "local-run"

    lines = [f"project={project}", f"idea={idea}", f"feedback={feedback}", f"event={event_name}"]
    print("\n".join(lines))
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
