# Validate and sanitize cast.json and story.json before Remotion touches them.
# Runs standalone (no schema imports needed): mirrors src/schema in Python so the
# orchestrator can auto-map or reject invalid clip names, expressions, sets, looks,
# cues and character IDs, and report short single-line errors for retry loops.
#
#   python -I orchestrator/validate_assets.py projects/<name>   # sanitize in place
from __future__ import annotations

import json
import os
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


HAIR_STYLES = ["sidePart", "bob", "long", "ponytail", "tufts", "bun", "curly", "spikyTop", "bald", "beanie", "rainHat"]
TORSO_KINDS = ["plain", "varsity", "stripes", "plaid", "coat"]


def _hair_style(v) -> str:
    t = str(v or "").strip()
    for h in HAIR_STYLES:
        if h.lower() == t.lower():
            return h
    t = t.lower()
    for key, style in (("pony", "ponytail"), ("long", "long"), ("bob", "bob"), ("bun", "bun"), ("knot", "bun"),
                       ("curl", "curly"), ("afro", "curly"), ("spik", "spikyTop"), ("bald", "bald"), ("buzz", "bald"),
                       ("shav", "bald"), ("rain", "rainHat"), ("beanie", "beanie"), ("hat", "beanie"), ("cap", "beanie"),
                       ("tuft", "tufts"), ("messy", "tufts")):
        if key in t:
            return style
    return "sidePart"


def _color_of(v, default: str) -> str:
    if isinstance(v, dict):
        v = v.get("color") or v.get("colour") or v.get("main")
    return _hex(v, default)


def _unit(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 else None


def _clean_character(d: dict) -> dict:
    """Rebuild a character that matches src/schema/cast.ts exactly (the schema is strict)."""
    skin = _hex(d.get("skin"), "#e8b894")
    hair_in = d.get("hair") if isinstance(d.get("hair"), dict) else {"color": d.get("hair")}
    hair = {"style": _hair_style(hair_in.get("style")), "color": _hex(hair_in.get("color"), "#4a3220")}
    o = d.get("outfit") if isinstance(d.get("outfit"), dict) else {}
    tin = o.get("torso", o.get("top", o.get("shirt", o.get("jacket", o.get("body")))))
    tin = tin if isinstance(tin, dict) else {"color": tin}
    kind = str(tin.get("kind") or tin.get("type") or tin.get("pattern") or "plain").lower()
    kind = next((k for k in TORSO_KINDS if k in kind), "plain")
    c1 = _hex(tin.get("color"), "#3a6ea5")
    c2 = _hex(tin.get("color2") or tin.get("secondary") or tin.get("stripe"), "#f5f5f5")
    torso: dict = {"kind": kind, "color": c1}
    if kind == "varsity":
        torso["strip"] = _hex(tin.get("strip") or tin.get("color2"), "#f5f5f5")
        if tin.get("trim"):
            torso["trim"] = _hex(tin["trim"], "#f5f5f5")
    elif kind in ("stripes", "plaid"):
        torso["color2"] = c2
        bands = tin.get("bands")
        if kind == "stripes" and isinstance(bands, int) and not isinstance(bands, bool) and 2 <= bands <= 12:
            torso["bands"] = bands
    elif kind == "coat":
        torso["trim"] = _hex(tin.get("trim") or tin.get("color2"), "#f5f5f5")
    outfit: dict = {"torso": torso}
    sin = o.get("sleeves", o.get("sleeve"))
    if sin is not None:
        sin = sin if isinstance(sin, dict) else {"color": sin}
        sl = {"color": _hex(sin.get("color"), c1)}
        if _unit(sin.get("length")) is not None:
            sl["length"] = _unit(sin["length"])
        if sin.get("cuff"):
            sl["cuff"] = _hex(sin["cuff"], "#f5f5f5")
        outfit["sleeves"] = sl
    lin = o.get("legs", o.get("pants", o.get("bottom", o.get("trousers", o.get("skirt")))))
    lin = lin if isinstance(lin, dict) else {"color": lin}
    legs = {"color": _hex(lin.get("color"), "#2b3a67")}
    if _unit(lin.get("length")) is not None:
        legs["length"] = _unit(lin["length"])
    if lin.get("shoes"):
        legs["shoes"] = _hex(lin["shoes"], "#141826")
    outfit["legs"] = legs
    return {"skin": skin, "hair": hair, "outfit": outfit}


def validate_cast(cast) -> dict:
    if isinstance(cast, list):  # models sometimes return [{id:..}, ...]
        cast = {str(c.get("id") or c.get("name") or f"char{i}"): {k: v for k, v in c.items() if k not in ("id", "name")}
                for i, c in enumerate(cast) if isinstance(c, dict)}
    _require(isinstance(cast, dict) and cast, "cast", "cast must be an object of character id -> definition")
    out = {}
    for name, defn in cast.items():
        cid = re.sub(r"[^a-zA-Z0-9_]", "", str(name))
        cid = (cid[0].lower() + cid[1:]) if cid else ""
        if not re.match(r"^[a-z]", cid):
            cid = "c" + cid if cid else f"char{len(out)}"
        _require(isinstance(defn, dict), f"cast.{name}", "character must be an object")
        out[cid] = _clean_character(defn)
    return out


def _fix_face(v: str, ctx: str) -> str:
    return _map_name(str(v), FACES, FACE_ALIASES, "expression", ctx)


def _num(v, default: float) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def _vec(v, n: int, default: list) -> list:
    if isinstance(v, (list, tuple)) and len(v) >= n and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v[:n]):
        return [float(x) for x in v[:n]]
    return list(default)


def _soft_name(value, valid: list, aliases: dict, fallback: str) -> str:
    try:
        return _map_name(str(value), valid, aliases, "name", "")
    except ValidationIssue:
        return fallback if fallback in valid else valid[0]


def _int(v, default=None):
    if isinstance(v, bool):
        return default
    if isinstance(v, (int, float)) and v == v:
        return int(v)
    if isinstance(v, str) and v.strip().lstrip("-").isdigit():
        return int(v.strip())
    return default


ACTOR_KEYS = {"character", "pos", "yaw", "clips", "faces", "path", "talk", "look", "blink", "contactShadow", "prop", "propColor", "to"}
SHOT_KEYS = {"id", "frames", "cue", "cueSound", "set", "setParams", "look", "actors", "camera", "shadow", "vfx", "crowds",
             "lookOverrides", "motionBlur", "startAt", "sound"}


def _pick(d: dict, keys) -> dict:
    return {k: d[k] for k in keys if k in d}


def _strict_shot(shot: dict) -> None:
    """Drop every key the strict shot schema (src/schema/shots.ts) would reject."""
    for k in [k for k in shot if k not in SHOT_KEYS]:
        del shot[k]
    for k in ("setParams", "lookOverrides"):
        if k in shot and not isinstance(shot[k], dict):
            del shot[k]
    if "startAt" in shot and not isinstance(shot["startAt"], (int, float)):
        del shot["startAt"]
    mb = shot.get("motionBlur")
    if mb is not None and mb not in ("auto", "off") and not (isinstance(mb, list) and all(isinstance(r, list) and len(r) == 2 for r in mb)):
        del shot["motionBlur"]
    for a in shot["actors"]:
        for k in [k for k in a if k not in ACTOR_KEYS]:
            del a[k]
        a["clips"] = [_pick(c, ("clip", "at", "word")) for c in a["clips"]]
        a["faces"] = [_pick(f, ("f", "word", "v")) for f in a["faces"]]
        a["path"] = [_pick(k, ("f", "u", "word", "pos")) for k in a.get("path", [])] if a.get("path") else None
        if a["path"] is None:
            del a["path"]
        if "yaw" in a and not isinstance(a["yaw"], (int, float)):
            del a["yaw"]
        if "look" in a and _vec(a["look"], 2, []) == []:
            del a["look"]
        if "blink" in a and not isinstance(a["blink"], bool):
            del a["blink"]
        if "contactShadow" in a and _unit(a["contactShadow"]) is None:
            del a["contactShadow"]
        if a.get("prop") != "spear":
            a.pop("prop", None)
        if "propColor" in a and not isinstance(a["propColor"], str):
            del a["propColor"]
    cam = shot["camera"]
    shot["camera"] = {"keys": [_pick(k, ("u", "f", "pos", "target", "ease")) for k in cam["keys"]]}
    if isinstance(cam.get("fov"), (int, float)):
        shot["camera"]["fov"] = min(100.0, max(10.0, float(cam["fov"])))
    if isinstance(cam.get("roll"), (int, float)):
        shot["camera"]["roll"] = float(cam["roll"])
    for k in shot["camera"]["keys"]:
        if "ease" in k and not isinstance(k["ease"], str):
            del k["ease"]
    if "shadow" in shot:
        sh = shot["shadow"]
        if isinstance(sh, dict) and _vec(sh.get("focus"), 3, []) and isinstance(sh.get("extent"), (int, float)) and sh["extent"] > 0:
            shot["shadow"] = {"focus": _vec(sh["focus"], 3, [0, 0, 0]), "extent": float(sh["extent"])}
        else:
            del shot["shadow"]
    if shot.get("crowds"):
        good = []
        for c in shot["crowds"]:
            cnt, area = _int(c.get("count")), _vec(c.get("area"), 4, [])
            if cnt and 1 <= cnt <= 2000 and area:
                good.append({"palette": c["palette"], "count": cnt, "area": area})
        if good:
            shot["crowds"] = good
        else:
            del shot["crowds"]


def auto_frame(shots: list) -> None:
    """Gemini invents camera coordinates that often miss the characters. Re-aim every camera at the actors.

    Convention (matches projects/example): yaw 0 faces +Z, so a camera on the actor's front side sits at
    centroid + d * (sin yaw, cos yaw), about head height (3.6) looking at the centroid.
    """
    import math

    for i, shot in enumerate(shots):
        actors = shot.get("actors") or []
        if not actors:
            continue
        pts = [a["pos"] for a in actors]
        cx, cz = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        for a in actors:  # actors without a yaw look at the others (or at the camera when alone)
            if "yaw" not in a:
                others = [p for p in pts if p is not a["pos"]]
                if others:
                    ox, oz = sum(p[0] for p in others) / len(others), sum(p[1] for p in others) / len(others)
                    a["yaw"] = round(math.degrees(math.atan2(ox - a["pos"][0], oz - a["pos"][1])), 1)
                else:
                    a["yaw"] = 0.0
        spread = max(math.hypot(p[0] - cx, p[1] - cz) for p in pts)
        base = actors[0]["yaw"] if len(actors) == 1 else 0.0
        ang = math.radians(base + (18 if i % 2 else -18))
        d0, d1 = 10.5 + 1.4 * spread, 8.5 + 1.4 * spread
        keys = []
        for u, d in ((0.0, d0), (1.0, d1)):
            keys.append({"u": u, "pos": [round(cx + math.sin(ang) * d, 2), 4.6, round(cz + math.cos(ang) * d, 2)],
                         "target": [round(cx, 2), 3.6, round(cz, 2)]})
        shot["camera"] = {"fov": 45.0, "keys": keys}


def validate_story(story, cast: dict) -> dict:
    """Repair, never reject, anything the model got slightly wrong. Only an unusable story raises."""
    _require(isinstance(story, dict), "story", "story must be an object with a shots list")
    shots = story.get("shots")
    _require(isinstance(shots, list) and any(isinstance(x, dict) for x in shots), "story.shots", "needs a non-empty list of shot objects")
    story["shots"] = shots = [x for x in shots if isinstance(x, dict)]
    story["fps"] = 30
    story["width"] = _int(story.get("width"), 720) or 720
    story["height"] = _int(story.get("height"), 960) or 960
    for key in ("names", "sfx"):
        if not isinstance(story.get(key), list):
            story[key] = []
    known = list((cast or {}).keys())
    lower = {k.lower(): k for k in known}
    changes: list[str] = []
    seen_ids: set[str] = set()

    for i, shot in enumerate(shots):
        sid = re.sub(r"[^a-zA-Z0-9_\-]", "_", str(shot.get("id", f"shot{i + 1}")))[:40] or f"shot{i + 1}"
        while sid in seen_ids:
            sid += "_"
        seen_ids.add(sid)
        shot["id"] = sid
        if not (isinstance(shot.get("frames"), int) and shot["frames"] > 0):
            shot.pop("frames", None)
        shot["set"] = _soft_name(shot.get("set", "townStreet"), SETS, SET_ALIASES, "townStreet")
        shot["look"] = _soft_name(shot.get("look", "DAY_SUN"), LOOKS, LOOK_ALIASES, "DAY_SUN")
        actors_out = []
        for a in shot.get("actors") or []:
            if not isinstance(a, dict):
                continue
            ch = str(a.get("character", ""))
            if known and ch not in known:
                ch = lower.get(ch.lower(), known[0] if len(known) == 1 else "")
                if not ch:
                    changes.append(f"shot '{sid}': dropped actor with unknown character {a.get('character')!r}")
                    continue
            a["character"] = ch
            a["pos"] = _vec(a.get("pos"), 2, [0, 0])
            clips = []
            for c in a.get("clips") or []:
                if not isinstance(c, dict):
                    continue
                fixed = _soft_name(c.get("clip", "rest"), CLIPS, CLIP_ALIASES, "rest")
                if fixed != c.get("clip"):
                    changes.append(f"shot '{sid}' clip {c.get('clip')!r} -> {fixed!r}")
                c["clip"] = fixed
                if _int(c.get("at")) is None and _int(c.get("word")) is None:
                    c["at"] = 0
                clips.append(c)
            a["clips"] = clips
            faces = []
            for f in a.get("faces") or []:
                if not isinstance(f, dict):
                    continue
                raw = f.get("v", f.get("face", f.get("expression", "neutralTalk")))
                fixed = _soft_name(raw, FACES, FACE_ALIASES, "neutralTalk")
                if fixed != raw:
                    changes.append(f"shot '{sid}' face {raw!r} -> {fixed!r}")
                f["v"] = fixed
                for junk in ("face", "expression"):
                    f.pop(junk, None)
                if _int(f.get("f")) is None and _int(f.get("word")) is None:
                    f["f"] = 0
                faces.append(f)
            a["faces"] = faces
            talk = a.get("talk")
            if not (talk is None or isinstance(talk, bool) or (isinstance(talk, list) and len(talk) == 2 and all(_int(x) is not None for x in talk))):
                a.pop("talk", None)
            elif isinstance(talk, list):
                a["talk"] = [_int(talk[0]), _int(talk[1])]
            to = a.get("to")
            if to is not None:
                if isinstance(to, (list, tuple)) and len(to) == 2 and all(isinstance(x, (int, float)) for x in to):
                    a["to"] = [float(to[0]), float(to[1])]
                else:
                    a.pop("to", None)
            path = []
            for k in a.get("path") or []:
                if isinstance(k, dict) and isinstance(k.get("pos"), list) and len(k["pos"]) >= 2 and any(x in k for x in ("f", "u", "word")):
                    k["pos"] = _vec(k["pos"], 2, [0, 0])
                    path.append(k)
            if path:
                a["path"] = path
            else:
                a.pop("path", None)
            actors_out.append(a)
        shot["actors"] = actors_out
        cam = shot.get("camera") if isinstance(shot.get("camera"), dict) else {}
        keys = []
        for k in cam.get("keys") or []:
            if not isinstance(k, dict):
                continue
            u, f = k.get("u"), _int(k.get("f"))
            if not isinstance(u, (int, float)) or isinstance(u, bool):
                if f is None:
                    u = 0.0 if not keys else 1.0
                else:
                    u = None
            else:
                u = min(1.0, max(0.0, float(u)))
            key = {"pos": _vec(k.get("pos"), 3, [0, 2, 6]), "target": _vec(k.get("target"), 3, [0, 1, 0])}
            if u is not None:
                key["u"] = u
            else:
                key["f"] = f
            keys.append(key)
        if not keys:
            keys = [{"u": 0.0, "pos": [0, 2, 6], "target": [0, 1, 0]}, {"u": 1.0, "pos": [0, 2, 5], "target": [0, 1, 0]}]
        cam["keys"] = keys
        shot["camera"] = cam
        vfx = []
        for v in shot.get("vfx") or []:
            if isinstance(v, dict) and str(v.get("type", "")).lower() in VFX:
                v["type"] = str(v["type"]).lower()
                vfx.append(v)
        if vfx:
            shot["vfx"] = vfx
        else:
            shot.pop("vfx", None)
        crowds = [c for c in (shot.get("crowds") or []) if isinstance(c, dict) and str(c.get("palette", "")) in ("fire", "water")]
        if crowds:
            shot["crowds"] = crowds
        else:
            shot.pop("crowds", None)
        if shot.get("sound") not in (None, "hit", "whoosh"):
            shot.pop("sound", None)

    for shot in shots:
        _strict_shot(shot)
    if os.environ.get("AUTO_FRAME", "1") != "0":
        auto_frame(shots)
    for msg in changes[:40]:
        print(f"[sanitize] {msg}", flush=True)
    return story


def fix_timing(story: dict, nwords: int) -> None:
    """Clamp every word index into 0..nwords-1 and make shot cues strictly increasing."""
    top = max(0, nwords - 1)
    clamp = lambda v: min(top, max(0, int(v)))
    shots = story["shots"]
    has_sound_words = bool(story.get("soundWords"))
    cues = []
    for i, shot in enumerate(shots):
        if not has_sound_words:
            shot.pop("cueSound", None)
        cues.append(_int(shot.get("cue")))
        for a in shot.get("actors", []):
            for c in a.get("clips", []) + a.get("faces", []):
                if _int(c.get("word")) is not None:
                    c["word"] = clamp(c["word"])
            if isinstance(a.get("talk"), list):
                lo, hi = clamp(a["talk"][0]), clamp(a["talk"][1])
                a["talk"] = [min(lo, hi), max(lo, hi)]
            for k in a.get("path", []):
                if _int(k.get("word")) is not None:
                    k["word"] = clamp(k["word"])
    n = len(shots)
    ok = all(c is not None and 0 <= c <= top for c in cues) and cues[0] == 0 and all(cues[i] < cues[i + 1] for i in range(n - 1))
    if ok or (all(shot.get("cueSound") is not None for shot in shots) and has_sound_words):
        return
    for i, shot in enumerate(shots):
        shot["cue"] = clamp(round(i * (top + 1) / n)) if top + 1 >= n else clamp(i)
        shot.pop("cueSound", None)


def clamp_to_words(project_dir: str) -> None:
    """Re-run the timing repair against the real words.json (after voice alignment)."""
    import os

    wp, sp = os.path.join(project_dir, "words.json"), os.path.join(project_dir, "story.json")
    data = json.load(open(wp, encoding="utf-8"))
    words = data["words"] if isinstance(data, dict) else data
    story = json.load(open(sp, encoding="utf-8"))
    fix_timing(story, len(words))
    with open(sp, "w", encoding="utf-8") as f:
        json.dump(story, f, indent=2)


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
        script_file = os.path.join(project_dir, "script.txt")
        nwords = len(open(script_file, encoding="utf-8").read().split()) if os.path.exists(script_file) else 0
        if nwords:
            fix_timing(story, nwords)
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
