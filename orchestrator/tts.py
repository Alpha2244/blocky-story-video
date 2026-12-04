# Narration synthesis: ElevenLabs when configured, seamless fallback to edge-tts.
from __future__ import annotations

import os
import subprocess
import sys
import urllib.error
import urllib.request

SAMPLE_RATE = 48000


def _which_ffmpeg() -> str:
    return "ffmpeg"


def _to_mono_wav(src: str, dst: str) -> None:
    subprocess.run(
        [_which_ffmpeg(), "-y", "-i", src, "-ac", "1", "-ar", str(SAMPLE_RATE), dst],
        check=True, capture_output=True,
    )


def _elevenlabs(text: str, out_path: str, timeout: int = 120) -> bool:
    key = os.environ.get("ELEVENLABS_API_KEY")
    voice = os.environ.get("ELEVENLABS_VOICE_ID")
    if not key or not voice:
        return False
    model = os.environ.get("ELEVENLABS_MODEL", "eleven_multilingual_v2")
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=mp3_44100_128"
    req = urllib.request.Request(
        url,
        data=None,  # replaced below
        headers={"xi-api-key": key, "Content-Type": "application/json"},
        method="POST",
    )
    import json

    req.data = json.dumps({"text": text, "model_id": model}).encode("utf-8")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            mp3 = resp.read()
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as e:
        print(f"[tts] ElevenLabs failed ({e}); falling back to edge-tts", flush=True)
        return False
    tmp = out_path + ".eleven.mp3"
    with open(tmp, "wb") as f:
        f.write(mp3)
    _to_mono_wav(tmp, out_path)
    os.remove(tmp)
    return True


def _edge_tts(text: str, out_path: str) -> bool:
    voice = os.environ.get("EDGE_TTS_VOICE", "en-US-GuyNeural")
    tmp = out_path + ".edge.mp3"
    try:
        # Edge-tts retries transient errors itself; short timeout keeps CI moving.
        subprocess.run(
            [sys.executable, "-m", "edge_tts", "--voice", voice, "--text", text, "--write-media", tmp],
            check=True, timeout=180, capture_output=True,
        )
    except (subprocess.SubprocessError, FileNotFoundError) as e:
        print(f"[tts] edge-tts failed ({type(e).__name__})", flush=True)
        return False
    _to_mono_wav(tmp, out_path)
    os.remove(tmp)
    return True


def synthesize(text: str, out_path: str) -> str:
    """Write narration WAV. ElevenLabs first (if configured), then edge-tts.

    Raises RuntimeError with a one-line message when both fail."""
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    provider = os.environ.get("TTS_PROVIDER", "").lower()
    order = ["elevenlabs", "edge"] if provider != "edge" else ["edge"]
    for backend in order:
        ok = _elevenlabs(text, out_path) if backend == "elevenlabs" else _edge_tts(text, out_path)
        if ok:
            print(f"[tts] narration via {backend} -> {out_path}", flush=True)
            return out_path
    raise RuntimeError("tts: no synthesis backend succeeded (install edge-tts and check network)")


def fallback_words_json(text: str, out_path: str, fps: int = 30) -> None:
    """Uniform word timing when the whisper aligner is unavailable in CI.
    Same shape scripts/align.py writes: { speech_end, words: [{w, t, end}] } in seconds."""
    words = text.split()
    wpm = 188.0
    entries = []
    t = 0.0
    for w in words:
        dur = 60.0 / wpm
        entries.append({"w": w, "t": round(t, 3), "end": round(t + dur * 0.85, 3)})
        t += dur + 0.36  # ~0.36 s pause, in line with the measured median
    import json

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"speech_end": round(t, 3), "words": entries}, f, indent=2)
