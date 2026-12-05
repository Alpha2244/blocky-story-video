# Pipeline stages for the blocky 3D story studio.
# Each stage is idempotent and reuses already-validated artifacts unless new
# edit feedback changes its inputs (state.json holds the last feedback hash).
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(__file__))
import chunks
import gates
import gemini_guard
import tts
import validate_assets

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FPS = 30
# GitHub runners have no GPU: use Chrome's software (SwiftShader) WebGL, which newer Chrome only allows with this flag.
GL_ARGS = ["--gl=swangle", '--chromium-flags={"enable-unsafe-swiftshader":true}']
STORY_SYSTEM = (
    "You write data files for a blocky-avatar story video engine. Characters are rigid blocks with flat "
    "drawn faces in a hazy 3D town. Original stories only. Valid names — clips: "
    + ", ".join(validate_assets.CLIPS)
    + "; faces: " + ", ".join(validate_assets.FACES)
    + "; sets: " + ", ".join(validate_assets.SETS)
    + "; looks: " + ", ".join(validate_assets.LOOKS)
    + "; vfx: " + ", ".join(validate_assets.VFX)
    + ". Story length 150-190 words (a video of about 55-65 seconds), 8 shots, one shot per sentence or two."
)


def run(cmd: list[str], *, cwd: str | None = None, timeout: int = 1800, stream: bool = False) -> None:
    print(f"[run] {' '.join(c if len(c) < 80 else c[:77] + '...' for c in cmd)}", flush=True)
    t0 = time.time()
    if not stream:
        r = subprocess.run(cmd, cwd=cwd or REPO, capture_output=True, text=True, timeout=timeout)
        rc, tail = r.returncode, (r.stderr or r.stdout).strip().splitlines()
    else:  # long renders: show progress in the log (at most one line every 30 s)
        proc = subprocess.Popen(cmd, cwd=cwd or REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        timer = threading.Timer(timeout, proc.kill)
        timer.start()
        keep, last_print = deque(maxlen=30), 0.0
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                keep.append(line)
                if time.time() - last_print >= 30:
                    last_print = time.time()
                    print(f"[progress] {line[:160]}", flush=True)
            rc = proc.wait()
        finally:
            timer.cancel()
        tail = list(keep)
    took = int(time.time() - t0)
    print(f"[time] {cmd[1] if cmd[0] == 'npx' and len(cmd) > 1 else cmd[0]} took {took // 60}m{took % 60:02d}s", flush=True)
    if rc != 0:
        raise RuntimeError(f"command failed ({' '.join(cmd[:3])}): {tail[-1][:300] if tail else 'no output'}")


def run_parallel(cmds: list[list[str]], *, cwd: str | None = None) -> None:
    """Independent renders in parallel; each writes unique files so no races."""
    if not cmds:
        return
    with ThreadPoolExecutor(max_workers=min(4, len(cmds))) as pool:
        futs = [pool.submit(run, c, cwd=cwd, stream=True) for c in cmds]
        for f in futs:
            f.result()


def _rel(project: str) -> str:
    """Repo-relative project dir: the TS/Python helper scripts take projects/<name>, not the bare name."""
    return f"projects/{project}"


def _p(project: str, *parts: str) -> str:
    return os.path.join(REPO, "projects", project, *parts)


# ---------------------------------------------------------------------------
# state
# ---------------------------------------------------------------------------
def _state_path(project: str) -> str:
    return _p(project, "state.json")


def load_state(project: str) -> dict:
    try:
        return json.load(open(_state_path(project), encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(project: str, state: dict) -> None:
    with open(_state_path(project), "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def _feedback_changed(project: str, feedback: str | None) -> bool:
    state = load_state(project)
    if feedback is None:
        return False
    return state.get("feedback_hash") != hashlib.sha256(feedback.encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# stage: story (script + cast + story.json)
# ---------------------------------------------------------------------------
def gen_story(project: str, idea: str, feedback: str | None = None, retries: int = 5) -> None:
    """Generate script.txt, cast.json, story.json via Gemini, validate+sanitize."""
    feedback = feedback or None  # CI passes "" when there is no feedback
    if os.environ.get("REBUILD_FROM_STATE") == "1":
        os.makedirs(_p(project), exist_ok=True)
        _restore_state(project)
        if all(os.path.exists(_p(project, n)) for n in ("script.txt", "cast.json", "story.json")):
            stats = validate_assets.sanitize_project(_p(project))
            state = load_state(project)
            state["story"] = stats
            save_state(project, state)
            print(f"[story] rebuilt from the saved version, no Gemini call ({stats['characters']} characters, {stats['shots']} shots)", flush=True)
            return
        print("[story] no saved version found; generating a new story", flush=True)
    reuse = (os.path.exists(_p(project, "story.json"))
             and os.path.exists(_p(project, "cast.json"))
             and os.path.exists(_p(project, "script.txt"))
             and not _feedback_changed(project, feedback))
    if reuse and feedback is None:
        print("[story] reusing existing validated script/cast/story", flush=True)
        return
    os.makedirs(_p(project), exist_ok=True)
    if feedback:
        _restore_state(project)
    previous = ""
    if feedback and os.path.exists(_p(project, "script.txt")) and os.path.exists(_p(project, "cast.json")):
        try:
            previous = ("\n\nCURRENT VERSION (change only what the feedback asks, keep everything else):\nscript: "
                        + open(_p(project, "script.txt"), encoding="utf-8").read()
                        + "\ncast: " + open(_p(project, "cast.json"), encoding="utf-8").read())
        except OSError:
            previous = ""
    fb = f"\n\nEDIT FEEDBACK from the user — apply it:\n{feedback}\n" if feedback else ""
    prompt = (
        f"Write an original short story video for the idea: {idea or 'a cozy town story with a small mishap'}.{fb}{previous}\n\n"
        "Return a JSON object with keys: script (plain narration text, 150-190 words, never fewer than 150), "
        "cast (object of character id -> {skin, hair:{style,color}, outfit:{torso:{kind,color,...}, sleeves:{...}, legs:{...}}}), "
        "story (object: {fps:30, width:720, height:960, names:[...], sfx:[...], shots:[...]}) where every shot has "
        "id, cue (index of the word the shot starts on), set, look, actors[{character, pos:[x,z], "
        "clips:[{\"clip\":\"<clip name>\",\"word\":<word index>}], faces:[{\"word\":<word index>,\"v\":\"<expression NAME from the list>\"}], talk:[firstWordIndex,lastWordIndex], to:[x,z] if they walk}], "
        "camera{keys:[{u, pos:[x,y,z], target:[x,y,z]}]} with u in 0..1. Actors' characters must be ids from cast. "
        "Faces: v MUST be an expression name, never a number. Faces change on motivating words; speakers need talk ranges."
    )
    base_prompt = prompt
    for attempt in range(1, retries + 1):
        try:
            data = gemini_guard.generate_json(prompt, system=STORY_SYSTEM)
            if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
                data = data[0]
            if not isinstance(data, dict) or not all(k in data for k in ("script", "cast", "story")):
                raise validate_assets.ValidationIssue("reply must be one JSON object with keys script, cast, story")
            n_words = len(str(data.get("script", "")).split())
            if attempt < retries and not 140 <= n_words <= 260:  # the video must run at least ~50 s
                raise validate_assets.ValidationIssue(
                    f"the script has {n_words} words; it must have 150 to 190 words (about 55-65 seconds when spoken)")
            with open(_p(project, "script.txt"), "w", encoding="utf-8") as f:
                f.write(str(data.get("script", "")).strip() + "\n")
            with open(_p(project, "cast.json"), "w", encoding="utf-8") as f:
                json.dump(data.get("cast", {}), f, indent=2)
            with open(_p(project, "story.json"), "w", encoding="utf-8") as f:
                json.dump(data.get("story", {}), f, indent=2)
            stats = validate_assets.sanitize_project(_p(project))
            state = load_state(project)
            if feedback is not None:
                state["feedback_hash"] = hashlib.sha256(feedback.encode()).hexdigest()[:16]
            state["story"] = stats
            save_state(project, state)
            print(f"[story] ok ({stats['characters']} characters, {stats['shots']} shots)", flush=True)
            return
        except (validate_assets.ValidationIssue, gemini_guard.GeminiError) as e:
            if isinstance(e, gemini_guard.GeminiError) and "no usable" in str(e):
                raise
            msg = str(e).replace("\n", " ")
            print(f"[story] attempt {attempt}: {msg}", flush=True)
            prompt = (
                base_prompt + f"\n\nYour previous reply failed validation with exactly this error: {msg}\n"
                "Return the FULL corrected JSON object with keys script, cast, story (JSON only). "
                "Colours must be hex like #f2c9a5."
            )
    raise RuntimeError(f"story: validation failed after {retries} retries")


# ---------------------------------------------------------------------------
# stage: voice (TTS + word alignment)
# ---------------------------------------------------------------------------
def gen_voice(project: str, feedback: str | None = None) -> None:
    feedback = feedback or None
    wav = _p(project, "audio", "narration.wav")
    words = _p(project, "words.json")
    script_path = _p(project, "script.txt")
    reuse = os.path.exists(wav) and os.path.exists(words) and not _feedback_changed(project, feedback)
    if reuse and feedback is None:
        print("[voice] reusing existing narration and words.json", flush=True)
        return
    os.makedirs(_p(project, "audio"), exist_ok=True)
    text = open(script_path, encoding="utf-8").read()
    tts.synthesize(text, wav)
    # Prefer the whisper aligner; fall back to uniform timings in CI.
    try:
        run([sys.executable, "scripts/align.py", wav, script_path, words], timeout=900)
    except RuntimeError as e:
        print(f"[voice] aligner unavailable ({e}); using uniform timings", flush=True)
        tts.fallback_words_json(text, words, FPS)
    state = load_state(project)
    if feedback is not None:
        state["feedback_hash"] = hashlib.sha256(feedback.encode()).hexdigest()[:16]
    save_state(project, state)


# ---------------------------------------------------------------------------
# stage: build (final.json, storyboard sheet, mixed audio)
# ---------------------------------------------------------------------------
def build_project(project: str) -> dict:
    out_dir = os.path.join(REPO, "out")
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(_p(project, "audio"), exist_ok=True)

    validate_assets.clamp_to_words(_p(project))  # word indexes must exist in the aligned words.json

    # Character + face sheets share projects/<name>/sheet.json, so render them one after the other.
    for program, comp, png in (("sheet.cast", "CastSheet", "cast"), ("sheet.faces", "FaceSheet", "faces")):
        run(["npx", "tsx", "scripts/sheet-props.ts", _rel(project), program], timeout=300)
        run(["npx", "remotion", "still", "src/index.ts", comp, f"out/{project}_{png}.png",
             f"--props=projects/{project}/sheet.json", *GL_ARGS], timeout=900, stream=True)

    # shots + final.json
    run(["npx", "tsx", "scripts/build-video.ts", _rel(project)], timeout=600)
    run(["npx", "tsx", "scripts/storyboard.ts", _rel(project)], timeout=600)

    # Storyboard preview renders in independent frame batches (parallel, no shared files).
    board = json.load(open(_p(project, "storyboard.json"), encoding="utf-8"))
    total = sum(s["frames"] for s in board["shots"]["shots"])
    batches = [(a, min(a + 16, total - 1)) for a in range(0, total, 17)]
    cmds = [[
        "npx", "remotion", "render", "src/index.ts", "Final", f"out/{project}_board",
        f"--props=projects/{project}/storyboard.json", "--sequence", "--image-format=jpeg",
        *GL_ARGS, "--concurrency=1", "--timeout=180000", f"--frames={a}-{b}",
    ] for a, b in batches]
    t_board = time.time()
    run_parallel(cmds)
    board_s = time.time() - t_board
    run([sys.executable, "-I", "scripts/board_sheet.py", _rel(project), f"out/{project}_board", f"out/{project}_storyboard.jpg"], timeout=300)

    # Mix narration + sfx into the final audio track.
    sounds = _p(project, "sounds.json")
    mix_cmd = [sys.executable, "-I", "scripts/mix_audio.py",
               _p(project, "audio", "narration.wav"), _p(project, "words.json"),
               os.path.join(REPO, "public", "audio", f"{project}.wav")]
    if os.path.exists(sounds):
        mix_cmd += ["--sounds", sounds, "--sfx-dir", "sfx"]
    run(mix_cmd, timeout=600)
    final_path = _p(project, "final.json")
    if not os.path.exists(final_path):
        raise RuntimeError("build: build-video.ts did not produce final.json")
    board_frames = total
    try:  # real video length, not the number of storyboard frames
        final = json.load(open(final_path, encoding="utf-8"))
        shots_list = final["shots"]["shots"] if isinstance(final["shots"], dict) else final["shots"]
        total = sum(int(sh["frames"]) for sh in shots_list)
    except (OSError, KeyError, ValueError, TypeError):
        pass
    # Rough render-time estimate from how long the storyboard frames took (minus ~60 s browser start-up).
    per_frame = max(0.5, (board_s - 60) / max(1, board_frames))
    # Real renders measured ~3x slower than the storyboard frames suggest (video is longer, effects heavier).
    calibration = float(os.environ.get("RENDER_CALIBRATION", "3.0"))
    est = int(per_frame * total / 2 / 60 * calibration) + 2  # final render uses 2 parallel tabs
    state = load_state(project)
    state["render_est_min"] = est
    save_state(project, state)
    print(f"[estimate] ~{per_frame:.1f}s per frame -> final render about {est} min at full size", flush=True)
    return {"storyboard": f"out/{project}_storyboard.jpg", "frames": total, "est_minutes": est}


def _render_scale(project: str) -> float:
    """Shrink the render when it would not finish inside the job time limit (software 3D is slow).

    Cost grows with pixel count (scale squared), so aim for about 200 minutes in total."""
    env = os.environ.get("RENDER_SCALE")
    if env:
        return float(env)
    est = load_state(project).get("render_est_min", 0)
    if est <= 200:
        return 1.0
    return max(0.4, int((200 / est) ** 0.5 * 20) / 20)


# ---------------------------------------------------------------------------
# stage: render + verify
# ---------------------------------------------------------------------------
def render_video(project: str) -> str:
    mp4 = os.path.join(REPO, "out", f"{project}.mp4")
    run(["npx", "remotion", "render", "src/index.ts", "Final", f"out/{project}.mp4",
         f"--props=projects/{project}/final.json", *GL_ARGS, "--crf=16",
         f"--scale={_render_scale(project)}", "--concurrency=2", "--timeout=180000"], timeout=19000, stream=True)
    if not os.path.exists(mp4):
        raise RuntimeError("render: mp4 missing after render")
    return mp4


def verify_video(project: str) -> str:
    mp4 = os.path.join(REPO, "out", f"{project}.mp4")
    try:
        run([sys.executable, "-I", "scripts/verify_final.py", mp4, _p(project), os.path.join(REPO, "out", f"{project}_verify.jpg")], timeout=900)
        return "verify_final.py: ok"
    except RuntimeError as e:
        return f"verify_final.py: WARN {e}"


def _issue_prefix() -> str | None:
    issue = gates._issue_number()
    return f"state/issue-{issue}" if issue else None


def _restore_state(project: str) -> None:
    """On a feedback run (fresh runner) fetch the previous script/cast/story so the model edits them."""
    prefix = _issue_prefix()
    if not prefix or not os.environ.get("GITHUB_REPOSITORY"):
        return
    try:
        for name in ("script.txt", "cast.json", "story.json"):
            if not os.path.exists(_p(project, name)):
                gates.fetch_file(prefix, name, _p(project, name))
    except Exception as e:  # never fail the run because of this
        print(f"[story] could not restore previous version ({type(e).__name__})", flush=True)


def publish_preview(project: str) -> str:
    """Upload the preview images (and the story state for feedback runs); return markdown for the comment."""
    issue = gates._issue_number()
    if not issue or not os.environ.get("GITHUB_REPOSITORY"):
        return ""
    try:
        run_id = os.environ.get("GITHUB_RUN_ID", "local")
        out = os.path.join(REPO, "out")
        imgs = gates.publish_files({
            "storyboard.jpg": os.path.join(out, f"{project}_storyboard.jpg"),
            "characters.png": os.path.join(out, f"{project}_cast.png"),
            "faces.png": os.path.join(out, f"{project}_faces.png"),
        }, f"previews/issue-{issue}/run-{run_id}")
        gates.publish_files({n: _p(project, n) for n in ("script.txt", "cast.json", "story.json")}, f"state/issue-{issue}")
        md = []
        for name, title in (("storyboard.jpg", "Storyboard (one frame per shot)"), ("characters.png", "Characters"), ("faces.png", "Faces")):
            if name in imgs:
                md.append(f"**{title}**\n\n![{title}]({imgs[name]}?raw=true)\n\n[open full size]({imgs[name]})")
        return "\n\n".join(md)
    except Exception as e:
        return f"(preview images could not be uploaded: {type(e).__name__})"


def _estimate_line(project: str, stats: dict) -> str:
    est, total = stats.get("est_minutes"), stats.get("frames")
    if not est or not total:
        return ""
    workers = len(chunks.plan(int(total)))
    minutes = int(est / workers) + 8  # per-worker share + set-up (install, browser download)
    return (f"The final video renders at full quality (720x960) on {workers} GitHub workers in parallel: "
            f"about {minutes} minutes ({int(total) / FPS:.0f} s of video).")


def stage_preview_body(project: str, stats: dict) -> str:
    lines = [
        f"**Preview for `{project}`** - {stats.get('frames', '?')} frames "
        f"({stats.get('frames', 0) / FPS:.0f}s), {stats.get('characters', '?')} characters, {stats.get('shots', '?')} shots.",
        "",
        publish_preview(project),
        "",
        _estimate_line(project, stats),
        "",
        "**Like it?** Reply `approve` and the final video renders (this takes a while).",
        "",
        "**Want changes?** Reply `feedback: ` followed by what to change, for example "
        "`feedback: make the baker taller with a red apron and end the story happily`. "
        "That cancels this run and makes a new preview.",
    ]
    return "\n".join(lines)
