#!/usr/bin/env bash
# Attach the final MP4 to a GitHub Release and link it on the issue.
set -euo pipefail
project="$1"
repo="$GITHUB_REPOSITORY"
issue="${GATE_ISSUE_NUMBER:-}"
tag="video-$(date -u +%Y%m%d)-$(printf %08d "${GITHUB_RUN_NUMBER:-0}")"
url="${GITHUB_SERVER_URL}/${repo}/actions/runs/${GITHUB_RUN_ID}"

mp4=$(ls out/*.mp4 2>/dev/null | head -n 1 || true)
if [ -z "$mp4" ]; then
  echo "no mp4 found; skipping release" >&2
  exit 0
fi

gh release create "$tag" "$mp4" \
  --repo "$repo" \
  --title "Story video: $project" \
  --notes "Rendered by the studio pipeline.

- Project: \`$project\`
- Run log: $url
- Artifacts (storyboard sheets, projects/ backup): attached to [this run]($url)." \
  --latest

if [ -n "$issue" ]; then
  gh issue comment "$issue" --repo "$repo" \
    --body "Final render is ready: [**download MP4 from the release**](https://github.com/${repo}/releases/tag/${tag}) (also kept as a backup in the run artifacts)."
fi
