# Entry point for the automated studio pipeline.
#
#   python orchestrator/main.py --project demo --idea "a lantern festival goes wrong"
#   python orchestrator/main.py --project demo --feedback "make the ending happier" --gate render
#
# Stages: story -> voice -> build -> [preview gate] -> render -> verify.
# "prepare" = story+voice+build+gate; CI then renders the frames on parallel workers (see the workflow).
# Every stage reuses its already-validated outputs unless new --feedback changes
# the story or voice inputs. The render gate posts a preview comment on the
# GitHub issue and waits for a human to reply "approve".
from __future__ import annotations

import argparse
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gates
import stages_3d


def main() -> int:
    ap = argparse.ArgumentParser(description="Blocky 3D story video pipeline")
    ap.add_argument("--project", required=True)
    ap.add_argument("--idea", default="", help="story idea (first run only)")
    ap.add_argument("--feedback", default=None, help="edit feedback; forces regeneration of story/voice")
    ap.add_argument("--stage", default="all", choices=["all", "prepare", "story", "voice", "build", "render", "verify"])
    ap.add_argument("--gate", default="render", choices=["none", "render"],
                    help="pause for an issue-comment approval before rendering")
    ap.add_argument("--gate-timeout", type=int, default=0, help="seconds to wait at a gate (0 = forever)")
    args = ap.parse_args()

    repo = stages_3d.REPO
    os.makedirs(os.path.join(repo, "out"), exist_ok=True)
    os.makedirs(os.path.join(repo, "public", "audio"), exist_ok=True)

    stats: dict = {}
    try:
        if args.stage in ("all", "prepare", "story"):
            stages_3d.gen_story(args.project, args.idea, args.feedback)
        if args.stage in ("all", "prepare", "voice"):
            stages_3d.gen_voice(args.project, args.feedback)
        if args.stage in ("all", "prepare", "build"):
            stats = stages_3d.build_project(args.project)
            stats.update(stages_3d.load_state(args.project).get("story", {}))
            if args.gate == "render" and args.stage in ("all", "prepare"):
                gates.run_gate("render", f"Preview ready: {args.project}",
                               stages_3d.stage_preview_body(args.project, stats), args.gate_timeout)
        if args.stage in ("all", "render"):
            mp4 = stages_3d.render_video(args.project)
            print(f"[main] rendered {mp4}", flush=True)
        if args.stage in ("all", "verify"):
            msg = stages_3d.verify_video(args.project)
            print(f"[main] {msg}", flush=True)
        # Status file picked up by .github/scripts/preview_comment.py.
        os.makedirs(os.path.join(repo, "out"), exist_ok=True)
        with open(os.path.join(repo, "out", ".pipeline_status.md"), "w", encoding="utf-8") as f:
            f.write(f"Pipeline finished for `{args.project}`.\n\n- storyboard: `out/{args.project}_storyboard.jpg`\n"
                    f"- final video: `out/{args.project}.mp4` (attached to a GitHub Release when the run succeeds)\n")
    except Exception as e:  # short, single-line failure for retry loops
        detail = traceback.format_exc().strip().splitlines()[-1]
        print(f"PIPELINE ERROR: {type(e).__name__}: {str(e).splitlines()[0][:200]} ({detail[:200]})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
