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
# Tried in order; the first that answers wins. Override with GEMINI_MODELS="a,b".
DEFAULT_MODELS = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.5-pro"]
TRANSIENT = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = int(os.environ.get("GEMINI_MAX_ATTEMPTS", "5"))


class GeminiError(RuntimeError):
    """Every model and retry was exhausted. str(err) is one short line."""


def _models() -> list[str]:
    raw = os.environ.get("GEMINI_MODELS")
    return [m.strip() for m in raw.split(",") if m.strip()] if raw else DEFAULT_MODELS


def _key() -> str:
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise GeminiError("GEMINI_API_KEY is not set; cannot call Gemini")
    return key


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
        "generationConfig": {"temperature": temperature, "maxOutputTokens": 32768},
    }
    if json_mode:
        payload["generationConfig"]["responseMimeType"] = "application/json"
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    last = "unknown error"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        for model in _models():
            try:
                data = _post(model, payload, timeout)
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in parts).strip()
                if text:
                    return text
                last = f"{model}: empty response"
            except urllib.error.HTTPError as e:
                last = f"{model}: HTTP {e.code}"
                if e.code in TRANSIENT and attempt < MAX_ATTEMPTS:
                    break  # stop cycling models, sleep, retry all
                if e.code not in TRANSIENT:
                    # 400/401/403 etc. will not improve with retries on this model
                    continue
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                last = f"{model}: {type(e).__name__}"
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
