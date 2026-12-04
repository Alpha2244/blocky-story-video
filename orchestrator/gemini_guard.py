# Resilient Gemini REST client: model fallback, exponential backoff on transient
# errors (429/500/502/503/504), and automatic JSON extraction/repair.
# Uses only the standard library so CI needs no extra credentials plumbing.
from __future__ import annotations

import json
import os
import random
import re
import time
import urllib.error
import urllib.request

API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
# Model names change often (old ones get shut down -> HTTP 404), so by default we ASK the API which
# models this key can use and pick the best text models. Override with GEMINI_MODELS="a,b".
FALLBACK_MODELS = ["gemini-3.5-flash", "gemini-3.6-flash", "gemini-2.5-flash", "gemini-2.5-pro"]
SKIP_WORDS = ("tts", "image", "live", "embed", "audio", "robotics", "computer-use", "learnlm",
              "imagen", "veo", "lyria", "aqa", "native", "banana", "customtools")
TRANSIENT = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = int(os.environ.get("GEMINI_MAX_ATTEMPTS", "5"))
_DEAD: set[str] = set()
_DISCOVERED: list[str] | None = None


class GeminiError(RuntimeError):
    """Every model and retry was exhausted. str(err) is one short line."""


def _key() -> str:
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise GeminiError("GEMINI_API_KEY is not set; add it in GitHub Settings > Secrets > Actions")
    return key.strip()


def _http_detail(e: urllib.error.HTTPError) -> str:
    try:
        msg = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")
    except Exception:
        msg = ""
    return f"HTTP {e.code}" + (f" ({msg[:160]})" if msg else "")


def _rank(name: str) -> tuple:
    n = name.lower()
    ver = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
    version = float(ver.group(1)) if ver else 0.0
    tier = 2 if "lite" in n else 0 if "flash" in n else 1 if "pro" in n else 3
    preview = 1 if re.search(r"preview|exp|latest", n) else 0
    return (tier, preview, -version, n)


def _pick_models(names: list[str]) -> list[str]:
    good = [n for n in names if n.startswith("gemini-") and not any(w in n for w in SKIP_WORDS)]
    return sorted(set(good), key=_rank)[:5]


def _discover() -> list[str]:
    """Ask the API which models this key may call for text generation."""
    names: list[str] = []
    url = f"{API_BASE}?pageSize=200&key={_key()}"
    with urllib.request.urlopen(urllib.request.Request(url), timeout=30) as resp:
        for m in json.loads(resp.read().decode("utf-8")).get("models", []):
            if "generateContent" in m.get("supportedGenerationMethods", []):
                names.append(m.get("name", "").split("/")[-1])
    return _pick_models(names)


def _models() -> list[str]:
    global _DISCOVERED
    raw = os.environ.get("GEMINI_MODELS")
    if raw:
        return [m.strip() for m in raw.split(",") if m.strip()]
    if _DISCOVERED is None:
        try:
            _DISCOVERED = _discover()
            print(f"[gemini] models available to this key: {', '.join(_DISCOVERED) or 'none'}", flush=True)
        except urllib.error.HTTPError as e:
            raise GeminiError(f"cannot list Gemini models: {_http_detail(e)} - check GEMINI_API_KEY") from None
        except (urllib.error.URLError, TimeoutError, ValueError):
            _DISCOVERED = []
    return _DISCOVERED or FALLBACK_MODELS


def _post(model: str, payload: dict, timeout: int) -> dict:
    url = f"{API_BASE}/{model}:generateContent?key={_key()}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _backoff(attempt: int) -> float:
    # Exponential with jitter: 2s, 4s, 8s, ... capped at 60s.
    return min(60.0, 2.0 ** attempt) + random.uniform(0, 1.0)


def generate(prompt: str, *, system: str | None = None, temperature: float = 0.8, timeout: int = 180, json_mode: bool = False) -> str:
    """Ask Gemini for text. Retries transient failures across all fallback models."""
    payload: dict = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": 24576},
    }
    if json_mode:
        payload["generationConfig"]["responseMimeType"] = "application/json"
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    last = "unknown error"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        live = [m for m in _models() if m not in _DEAD]
        if not live:
            raise GeminiError(f"no usable Gemini model; last error: {last}")
        transient = False
        for model in live:
            try:
                data = _post(model, payload, timeout)
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                if text:
                    return text
                last = f"{model}: empty response"
                transient = True
            except urllib.error.HTTPError as e:
                last = f"{model}: {_http_detail(e)}"
                print(f"[gemini] {last}", flush=True)
                if e.code in TRANSIENT:
                    transient = True
                else:
                    _DEAD.add(model)  # 400/401/403/404: retrying this model cannot help
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                last = f"{model}: {type(e).__name__}"
                transient = True
        if not transient:
            raise GeminiError(f"no usable Gemini model; last error: {last}")
        if attempt < MAX_ATTEMPTS:
            wait = _backoff(attempt)
            print(f"[gemini] attempt {attempt} failed ({last}); retrying in {wait:.1f}s", flush=True)
            time.sleep(wait)
    raise GeminiError(f"Gemini failed after {MAX_ATTEMPTS} attempts: {last}")


def _repair_json(text: str) -> str:
    """Strip fences/prose, trailing commas and unbalanced tails. Never changes a valid document."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    # Cut to the OUTERMOST JSON value: whichever of { or [ comes first.
    starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
    if starts:
        start = min(starts)
        closer = "}" if text[start] == "{" else "]"
        end = text.rfind(closer)
        text = text[start : end + 1] if end > start else text[start:]
    text = re.sub(r",\s*([}\]])", r"\1", text)
    # Close anything left open by a truncated reply (naive but safe for our flat string content).
    in_str, esc, stack = False, False, []
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack:
            stack.pop()
    if not in_str and stack:
        text = re.sub(r",\s*$", "", text) + "".join(reversed(stack))
    return text.strip()


def _smart_quotes(text: str) -> str:
    return text.replace("\u201c", '"').replace("\u201d", '"').replace("\u2019", "'")


def generate_json(prompt: str, *, system: str | None = None, temperature: float = 0.7) -> dict | list:
    """Ask Gemini for JSON and return the parsed object. Raises GeminiError on failure."""
    text = generate(prompt + "\n\nReply with ONLY the JSON, no prose, no code fences.", system=system,
                    temperature=temperature, json_mode=True)
    repaired = _repair_json(text)
    for candidate in (text.strip(), repaired, _smart_quotes(repaired)):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    # Last resort: ask the model to repair its own output against the error.
    fix_prompt = (
        "The following text must be valid JSON but fails to parse. Fix it and reply with ONLY the fixed JSON.\n\n"
        "TEXT:\n" + repaired[:8000]
    )
    fixed = _repair_json(generate(fix_prompt, system=system, temperature=0.0, json_mode=True))
    try:
        return json.loads(fixed)
    except json.JSONDecodeError as e:
        raise GeminiError(f"Gemini returned unparseable JSON ({e.msg} at line {e.lineno})") from None
