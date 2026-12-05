#!/usr/bin/env python3
"""Write the GitHub Actions matrix for the parallel render.  usage: render_plan.py projects/<name>"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "orchestrator"))
import chunks  # noqa: E402


def total_frames(project_dir: str) -> int:
    final = json.load(open(os.path.join(project_dir, "final.json"), encoding="utf-8"))
    shots = final["shots"]["shots"] if isinstance(final["shots"], dict) else final["shots"]
    return sum(int(s["frames"]) for s in shots)  # same rule as frames() in src/Root.tsx


def main() -> None:
    total = total_frames(sys.argv[1])
    ranges = chunks.plan(total)
    matrix = {"include": [{"i": f"{i:02d}", "a": a, "b": b} for i, (a, b) in enumerate(ranges)]}
    lines = [f"total_frames={total}", f"workers={len(ranges)}", "matrix=" + json.dumps(matrix, separators=(",", ":"))]
    print("\n".join(lines))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
