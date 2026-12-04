# Validate and sanitize cast.json and story.json before Remotion touches them.
# Runs standalone (no schema imports needed): mirrors src/schema in Python so the
# orchestrator can auto-map or reject invalid clip names, expressions, sets, looks,
# cues and character IDs, and report short single-line errors for retry loops.
#
#   python -I orchestrator/validate_assets.py projects/<name>   # sanitize in place
from __future__ import annotations

import json
import re
import sys

# ---------------------------------------------------------------------------
# Valid names, mirrored from the engine registries. Keep in sync with:
#   src/engine/anim/clips.ts, src/engine/avatar/faces.ts,
#   src/engine/sets/index.ts, src/engine/looks/index.ts
# ---------------------------------------------------------------------------
CLIPS = [
    "rest", "shrugOut", "wave", "handUpQuick", "pointUp", "armsUp", "castForward",
    "castUpBoth", "reachForward", "presentPlate", "cheerLoop", "walk", "runLeaning",
]
FACES = [
    "neutralTalk", "laugh", "bigHappy", "angryTalk", "angryFrown", "smug",
    "hollowShock", "deadpan", "blank", "worried", "disgust", "scream", "nervous",
    "grittedAngry", "happyArcs", "dotSmile", "eyesClosedTalk", "mouthSmall",
]
SETS = [
    "tabletPlaza", "nightField", "aerialKingdoms", "fireStreet", "waterStreet",
    "kitchen", "fireCourtyard", "waterCourtyard", "volcano",
]
LOOKS = [
    "DAY_COOL", "NIGHT_EMBER", "DAY_SUN", "RAIN_OVERCAST", "FIRE_WARM",
    "PEACH_HIGHKEY", "DUSK_MAGENTA", "INTERIOR_NEUTRAL",
]
VFX = ["embers", "flame", "fireballs", "rain", "steam", "water", "props", "cloud"]

# Common LLM spellings mapped onto real engine names. Unknown-but-close names
# are auto-mapped; hopeless ones are rejected with a one-line error.
CLIP_ALIASES = {
    "handsUp": "armsUp", "handup": "armsUp", "hand_up": "armsUp", "armUp": "armsUp",
    "hands_up": "armsUp", "raiseHands": "armsUp", "raiseHand": "armsUp",
    "run": "runLeaning", "running": "runLeaning", "sprint": "runLeaning",
    "cheer": "cheerLoop", "cheering": "cheerLoop", "celebrate": "cheerLoop",
    "point": "pointUp", "waving": "wave", "waveHi": "wave", "hello": "wave",
    "shrug": "shrugOut", "cast": "castForward", "castSpell": "castForward",
    "spell": "castForward", "castUp": "castUpBoth", "reach": "reachForward",
    "reachOut": "reachForward", "present": "presentPlate", "offer": "presentPlate",
    "hold": "presentPlate", "idle": "rest", "stand": "rest", "none": "rest",
    "holdUp": "handUpQuick", "handUp": "handUpQuick",
}
FACE_ALIASES = {
    "happy": "bigHappy", "smile": "bigHappy", "grin": "bigHappy", "joy": "bigHappy",
    "sad": "worried", "upset": "worried", "scared": "nervous", "afraid": "nervous",
    "shock": "hollowShock", "surprised": "hollowShock", "shocked": "hollowShock",
    "neutral": "blank", "idle": "blank", "talking": "neutralTalk", "talk": "neutralTalk",
    "angry": "angryFrown", "mad": "angryFrown", "furious": "grittedAngry",
    "confused": "worried", "disgusted": "disgust", "determined": "grittedAngry",
    "sleepy": "eyesClosedTalk", "singing": "mouthSmall", "sly": "smug",
    "crying": "scream", "panic": "scream", "laughing": "laugh", "giggle": "laugh",
}
SET_ALIASES = {
    "town": "fireStreet", "street": "fireStreet", "townStreet": "fireStreet", "streets": "fireStreet",
    "plaza": "tabletPlaza", "square": "tabletPlaza",
    "night": "nightField", "field": "nightField",
    "kingdom": "aerialKingdoms", "aerial": "aerialKingdoms", "sky": "aerialKingdoms",
    "courtyard": "fireCourtyard", "harbor": "waterCourtyard", "harbour": "waterCourtyard",
    "water": "waterStreet", "volcano": "volcano", "mountain": "volcano",
}
LOOK_ALIASES = {
    "day": "DAY_SUN", "sunny": "DAY_SUN", "noon": "DAY_SUN",
    "cool": "DAY_COOL", "cloudy": "DAY_COOL", "overcast": "RAIN_OVERCAST",
    "rain": "RAIN_OVERCAST", "storm": "RAIN_OVERCAST",
    "night": "NIGHT_EMBER", "evening": "NIGHT_EMBER", "ember": "NIGHT_EMBER",
    "fire": "FIRE_WARM", "warm": "FIRE_WARM", "dusk": "DUSK_MAGENTA",
    "magenta": "DUSK_MAGENTA", "sunset": "DUSK_MAGENTA",
    "interior": "INTERIOR_NEUTRAL", "indoors": "INTERIOR_NEUTRAL",
    "kitchen": "INTERIOR_NEUTRAL", "peach": "PEACH_HIGHKEY", "highkey": "PEACH_HIGHKEY",
}
WORD_RE = re.compile(r"^[a-z][a-zA-Z0-9_]*$")
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


COLOR_NAMES = {
    "peach": "#f2c9a5", "tan": "#d2a679", "beige": "#e8d3b0", "pale": "#f5dcc8", "fair": "#f3d2b3",
    "light": "#f1c9a5", "olive": "#c8a070", "brown": "#8d5a3b", "dark": "#5a3825", "ebony": "#3b2416",
    "black": "#1a1a1a", "white": "#f5f5f5", "gray": "#888888", "grey": "#888888", "silver": "#c0c0c0",
    "red": "#c0392b", "orange": "#e67e22", "yellow": "#f1c40f", "gold": "#d4a017", "green": "#2e8b57",
    "teal": "#1f9d9d", "blue": "#2e6fd9", "navy": "#1f2f5a", "purple": "#7d4cc2", "pink": "#e88aa8",
    "blonde": "#e2c275", "auburn": "#8b3a1f", "ginger": "#c8601e", "chestnut": "#6b3a22",
    "cream": "#f3e9cf", "khaki": "#bfae80", "maroon": "#7a1f2b", "cyan": "#2bb3c9",
}


def _hex(value, default: str = "#888888") -> str:
    """Accept '#abc', 'abcdef', color names ('peach', 'dark brown'); never raise."""
    v = str(value or "").strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", v):
        return v
    if re.fullmatch(r"#?[0-9a-f]{3}", v):
        v = v.lstrip("#")
        return "#" + "".join(c * 2 for c in v)
    if re.fullmatch(r"[0-9a-f]{6}", v):
        return "#" + v
    for word in reversed(re.findall(r"[a-z]+", v)):
        if word in COLOR_NAMES:
            return COLOR_NAMES[word]
    return default


def _fix_colors(node):
    """Recursively normalise every 'color' / 'colour' field inside an outfit/hair object."""
    if isinstance(node, dict):
        for k, val in list(node.items()):
            if k in ("color", "colour") and isinstance(val, str):
                node[k] = _hex(val)
            else:
                _fix_colors(val)
    elif isinstance(node, list):
        for item in node:
            _fix_colors(item)


class ValidationIssue(Exception):
    """Single-line error for the retry loop."""


def _one_line(context: str, problem: str) -> ValidationIssue:
    return ValidationIssue(f"{context}: {problem}")


def _map_name(value: str, valid: list[str], aliases: dict, kind: str, ctx: str) -> str:
    if value in valid:
        return value
    if value in aliases:
        return aliases[value]
    folded = value.strip().lower()
    for v in valid:
        if v.lower() == folded:
            return v
    for k, v in aliases.items():
        if k.lower() == folded:
            return v
    raise _one_line(ctx, f"unknown {kind} '{value}' (valid: {', '.join(valid[:8])})")


def _require(cond: bool, ctx: str, problem: str) -> None:
    if not cond:
        raise _one_line(ctx, problem)


def validate_cast(cast) -> dict:
    out = {}
    if isinstance(cast, list):  # models sometimes return [{id:..}, ...]
        cast = {str(c.get("id") or c.get("name") or f"char{i}"): {k: v for k, v in c.items() if k not in ("id", "name")}
                for i, c in enumerate(cast) if isinstance(c, dict)}
    _require(isinstance(cast or {}, dict), "cast", "cast must be an object of character id -> definition")
    for name, defn in (cast or {}).items():
        ctx = f"cast.{name}"
        _require(bool(WORD_RE.match(str(name))), ctx, f"invalid character id '{name}' (must match {WORD_RE.pattern})")
        _require(isinstance(defn, dict), ctx, "character must be an object")
        defn["skin"] = _hex(defn.get("skin"), "#e8b894")
        hair = defn.get("hair")
        if not isinstance(hair, dict):
            hair = {"style": "short", "color": hair if isinstance(hair, str) else "#4a3220"}
            defn["hair"] = hair
        hair["color"] = _hex(hair.get("color"), "#4a3220")
        outfit = defn.get("outfit") or {}
        _require(isinstance(outfit, dict), ctx + ".outfit", "outfit must be an object")
        _fix_colors(outfit)
        defn["outfit"] = outfit
        out[name] = defn
    return out


def _fix_face(v: str, ctx: str) -> str:
    return _map_name(str(v), FACES, FACE_ALIASES, "expression", ctx)


def validate_story(story: dict, cast: dict) -> dict:
    _require(isinstance(story, dict), "story", "story.json must be an object")
    shots = story.get("shots")
    _require(isinstance(shots, list) and shots, "story.shots", "needs at least one shot")
    if not isinstance(story.get("fps"), int):
        story["fps"] = 30
    known = set((cast or {}).keys()) | set(story.get("cast") or {})
    changes: list[str] = []

    for i, shot in enumerate(shots):
        sid = shot.get("id", f"shot{i + 1}")
        ctx = f"shot '{sid}'"
        shot["id"] = re.sub(r"[^a-zA-Z0-9_\-]", "_", str(sid))[:40]
        frames = shot.get("frames")
        _require(frames is None or (isinstance(frames, int) and frames > 0), ctx, "frames must be a positive integer")
        cue = shot.get("cue")
        cue_sound = shot.get("cueSound")
        _require(cue is not None or cue_sound is not None or i == 0, ctx, 'needs "cue" (word index) or "cueSound"')
        _require(cue is None or (isinstance(cue, int) and cue >= 0), ctx, "cue must be a non-negative word index")
        _require(cue_sound is None or (isinstance(cue_sound, int) and cue_sound >= 0), ctx, "cueSound must be a non-negative soundWord index")
        shot["set"] = _map_name(str(shot.get("set", "fireStreet")), SETS, SET_ALIASES, "set", ctx)
        shot["look"] = _map_name(str(shot.get("look", "DAY_SUN")), LOOKS, LOOK_ALIASES, "look", ctx)
        actors = shot.get("actors") or []
        _require(isinstance(actors, list), ctx, "actors must be a list")
        for a in actors:
            actx = f"{ctx} actor '{a.get('character')}'"
            if known and a.get("character") not in known:
                # try a case-insensitive match before rejecting
                match = next((k for k in known if k.lower() == str(a["character"]).lower()), None)
                if not match:
                    raise _one_line(actx, f"not in cast.json (known: {', '.join(sorted(known)[:8])})")
                changes.append(f"{actx}: '{a['character']}' -> '{match}'")
                a["character"] = match
            for clip_entry in a.get("clips") or []:
                cctx = f"{actx} clip"
                fixed = _map_name(str(clip_entry.get("clip", "rest")), CLIPS, CLIP_ALIASES, "clip", cctx)
                if fixed != clip_entry.get("clip"):
                    changes.append(f"{cctx}: '{clip_entry.get('clip')}' -> '{fixed}'")
                clip_entry["clip"] = fixed
                at, word = clip_entry.get("at"), clip_entry.get("word")
                _require(at is not None or word is not None, cctx, 'clip needs "at" (local frames) or "word" (word index)')
            for face_entry in a.get("faces") or []:
                fctx = f"{actx} face"
                fixed = _fix_face(str(face_entry.get("v", "blank")), fctx)
                if fixed != face_entry.get("v"):
                    changes.append(f"{fctx}: '{face_entry.get('v')}' -> '{fixed}'")
                face_entry["v"] = fixed
                at, word = face_entry.get("f"), face_entry.get("word")
                _require(at is not None or word is not None, fctx, 'face needs "f" (local frames) or "word" (word index)')
            talk = a.get("talk")
            _require(talk is None or isinstance(talk, bool) or (isinstance(talk, list) and len(talk) == 2), actx, 'talk must be true or [firstWord, lastWord]')
            to = a.get("to")
            _require(to is None or (isinstance(to, list) and len(to) == 2), actx, '"to" must be [x, z]')
            path = a.get("path") or []
            _require(len(path) >= 1 or not path, actx, "path must not be empty")
            for k in path:
                _require("pos" in k and ("f" in k or "u" in k or "word" in k), f"{actx} path key", 'needs "pos" and one of "f"/"u"/"word"')
        cam = shot.get("camera") or {}
        keys = cam.get("keys") or []
        _require(isinstance(keys, list) and keys, f"{ctx} camera", "camera needs at least one key")
        for k in keys:
            u, f = k.get("u"), k.get("f")
            _require(u is not None or f is not None, f"{ctx} camera key", 'needs "u" (0..1) or "f" (local frames)')
            if u is not None:
                _require(isinstance(u, (int, float)) and 0 <= u <= 1, f"{ctx} camera key", '"u" must be between 0 and 1')
            _require("pos" in k and "target" in k, f"{ctx} camera key", 'needs "pos" and "target"')
        for vfx_entry in shot.get("vfx") or []:
            vctx = f"{ctx} vfx"
            vtype = str(vfx_entry.get("type", ""))
            if VFX and vtype not in VFX and vtype.lower() in VFX:
                vfx_entry["type"] = vtype.lower()
            elif VFX and vtype not in VFX:
                raise _one_line(vctx, f"unknown vfx type '{vtype}' (valid: {', '.join(VFX)})")
        for crowd in shot.get("crowds") or []:
            _require(str(crowd.get("palette", "")) in ("fire", "water"), f"{ctx} crowd", "palette must be 'fire' or 'water'")

    for msg in changes:
        print(f"[sanitize] {msg}", flush=True)
    return story


def sanitize_project(project_dir: str) -> dict:
    """Validate and rewrite cast.json + story.json in place. Returns counts."""
    import os

    cast_path = os.path.join(project_dir, "cast.json")
    story_path = os.path.join(project_dir, "story.json")
    for p in (cast_path, story_path):
        if not os.path.exists(p):
            raise _one_line(os.path.basename(p), "file missing")
    try:
        cast = json.load(open(cast_path, encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise _one_line("cast.json", f"invalid JSON ({e.msg})") from None
    try:
        story = json.load(open(story_path, encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise _one_line("story.json", f"invalid JSON ({e.msg})") from None
    try:
        cast = validate_cast(cast)
        if isinstance(story, list):
            story = {"shots": story}
        story = validate_story(story, cast)
    except (AttributeError, TypeError, KeyError, ValueError, IndexError) as e:
        raise _one_line("story/cast", f"wrong shape ({type(e).__name__}: {e}); follow the exact JSON format") from None
    # Optional script/cue file: reject cue ids not matching any shot.
    script_path = os.path.join(project_dir, "script.json")
    if os.path.exists(script_path):
        try:
            script = json.load(open(script_path, encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise _one_line("script.json", f"invalid JSON ({e.msg})") from None
        shot_ids = {s["id"] for s in story["shots"]}
        for cue in script.get("cues", []):
            cid = str(cue.get("shot", ""))
            if shot_ids and cid not in shot_ids:
                raise _one_line(f"script.json cue '{cid}'", f"unknown shot id (valid: {', '.join(sorted(shot_ids)[:8])})")
    with open(cast_path, "w", encoding="utf-8") as f:
        json.dump(cast, f, indent=2)
    with open(story_path, "w", encoding="utf-8") as f:
        json.dump(story, f, indent=2)
    return {"characters": len(cast), "shots": len(story["shots"])}


if __name__ == "__main__":
    try:
        stats = sanitize_project(sys.argv[1] if len(sys.argv) > 1 else "projects/example")
        print(f"validate: ok ({stats['characters']} characters, {stats['shots']} shots)")
    except ValidationIssue as e:
        print(f"validate: ERROR {e}", file=sys.stderr)
        sys.exit(1)
