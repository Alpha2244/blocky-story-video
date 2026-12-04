# Post a run-status comment on the issue (failure notice; the success preview is
# posted by the gate inside orchestrator/main.py).
import json
import os
import subprocess


def gh(*args: str) -> None:
    subprocess.run(["gh", *args], check=True, capture_output=True, text=True)


def main() -> None:
    path = os.environ.get("GITHUB_EVENT_PATH", "")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        event = json.load(f)
    issue = (event.get("issue") or {}).get("number")
    if not issue:
        return
    repo = os.environ["GITHUB_REPOSITORY"]
    run_url = f"{os.environ['GITHUB_SERVER_URL']}/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    # The pipeline step writes its own result file when it finishes.
    body_path = "out/.pipeline_status.md"
    body = ""
    if os.path.exists(body_path):
        body = open(body_path, encoding="utf-8").read()
    else:
        body = (
            "The pipeline step did not complete. Check the log for `PIPELINE ERROR` — "
            f"the orchestrator reports single-line validation errors for quick retries.\n\n[Run log]({run_url})"
        )
    gh("issue", "comment", str(issue), "--repo", repo, "--body", body[:60000])


if __name__ == "__main__":
    main()
