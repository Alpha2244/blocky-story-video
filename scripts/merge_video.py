#!/usr/bin/env python3
"""Join the silent chunk videos and lay the mixed audio under them.

usage: merge_video.py <chunks_dir> <audio.wav> <out.mp4> <total_frames> [fps]
Chunks are chunk_00.mp4, chunk_01.mp4 ... in frame order (rendered with --muted).
"""
import os
import subprocess
import sys


def sh(cmd: list[str]) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {(r.stderr or r.stdout).strip().splitlines()[-1][:300] if (r.stderr or r.stdout).strip() else r.returncode}")
    return r.stdout.strip()


def frame_count(path: str) -> int:
    out = sh(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
              "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", path])
    return int(out.split(",")[0])


def main() -> None:
    chunks_dir, audio, out, total = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
    fps = int(sys.argv[5]) if len(sys.argv) > 5 else 30
    files = sorted(f for f in os.listdir(chunks_dir) if f.startswith("chunk_") and f.endswith(".mp4"))
    if not files:
        raise SystemExit("merge: no chunk files found")
    work = os.path.dirname(os.path.abspath(out))
    os.makedirs(work, exist_ok=True)
    listing = os.path.join(work, "chunks.txt")
    with open(listing, "w", encoding="utf-8") as f:
        for name in files:
            f.write(f"file '{os.path.abspath(os.path.join(chunks_dir, name))}'\n")
    video, duration = os.path.join(work, "joined_video.mp4"), f"{total / fps:.3f}"

    def mux(vcodec: list[str]) -> None:
        sh(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", listing] + vcodec + ["-an", video])
        sh(["ffmpeg", "-y", "-loglevel", "error", "-i", video, "-i", audio, "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-af", "apad", "-t", duration, "-movflags", "+faststart", out])

    mux(["-c", "copy"])
    got = frame_count(out)
    if got != total:  # copy-join drifted: re-encode once at near-lossless quality
        print(f"[merge] copy join gave {got} frames, expected {total}; re-encoding", flush=True)
        mux(["-c:v", "libx264", "-crf", "12", "-preset", "medium", "-pix_fmt", "yuv420p"])
        got = frame_count(out)
    if got != total:
        raise SystemExit(f"merge: expected {total} frames but the video has {got}")
    print(f"[merge] ok: {len(files)} chunks, {got} frames, {duration} s -> {out}", flush=True)


if __name__ == "__main__":
    main()
