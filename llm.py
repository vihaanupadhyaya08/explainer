"""Free LLM access: Gemini (free tier) first, optional Groq (free tier) as backup."""
from __future__ import annotations

import json
import re

from .config import Settings
from .util import HttpError, http, log


class LLMError(RuntimeError):
    pass


def extract_json(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I).strip()
    try:
        obj = json.loads(t)
    except json.JSONDecodeError:
        i, j = t.find("{"), t.rfind("}")
        if i < 0 or j <= i:
            raise ValueError("no JSON object found in model output")
        obj = json.loads(t[i : j + 1])
    if not isinstance(obj, dict):
        raise ValueError("model output is not a JSON object")
    return obj


def _gemini_call(s: Settings, model: str, system: str, prompt: str, temperature: float) -> str:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": 8192,
            "responseMimeType": "application/json",
        },
    }
    r = http("POST", url, json=body, headers={"x-goog-api-key": s.gemini_key}, timeout=120, retries=2)
    data = r.json()
    cands = data.get("candidates") or []
    if not cands:
        raise LLMError(f"no candidates returned: {str(data)[:300]}")
    parts = (cands[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text.strip():
        raise LLMError(f"empty response (finishReason={cands[0].get('finishReason')})")
    return text


def _gemini_discover(s: Settings) -> list[str]:
    """Ask the API which Flash models this key can use (model names change often)."""
    r = http(
        "GET",
        "https://generativelanguage.googleapis.com/v1beta/models",
        params={"pageSize": 200},
        headers={"x-goog-api-key": s.gemini_key},
    )
    names = []
    for m in r.json().get("models", []):
        n = m.get("name", "").split("/")[-1]
        if "generateContent" not in m.get("supportedGenerationMethods", []):
            continue
        if "flash" not in n or re.search(r"image|tts|live|audio|embed|robotics|computer|thinking|exp|vision", n):
            continue
        names.append(n)
    # full Flash models first (newest-looking name first), then Flash-Lite
    ordered = sorted([n for n in names if "lite" not in n], reverse=True) + sorted(
        [n for n in names if "lite" in n], reverse=True
    )
    return ordered[:4]


def _groq_call(s: Settings, system: str, prompt: str, temperature: float) -> str:
    body = {
        "model": s.groq_model,
        "messages": [
            {"role": "system", "content": system + " Respond with a single JSON object."},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
        "response_format": {"type": "json_object"},
        "max_tokens": 3000,
    }
    r = http(
        "POST",
        "https://api.groq.com/openai/v1/chat/completions",
        json=body,
        headers={"Authorization": f"Bearer {s.groq_key}"},
        timeout=120,
        retries=2,
    )
    return r.json()["choices"][0]["message"]["content"]


def generate_json(s: Settings, system: str, prompt: str, temperature: float = 0.9) -> dict:
    """Return a parsed JSON object from the first provider/model that works."""
    errors: list[str] = []

    if s.gemini_key:
        tried: set[str] = set()

        def try_models(models: list[str]) -> dict | None:
            for model in models:
                if model in tried:
                    continue
                tried.add(model)
                try:
                    out = extract_json(_gemini_call(s, model, system, prompt, temperature))
                    log.info("LLM: gemini/%s ok", model)
                    return out
                except (HttpError, LLMError, ValueError, KeyError) as e:
                    errors.append(f"gemini/{model}: {str(e)[:200]}")
                    log.warning("LLM gemini/%s failed: %s", model, str(e)[:200])
            return None

        result = try_models(list(s.gemini_models))
        if result is not None:
            return result
        try:
            result = try_models(_gemini_discover(s))
            if result is not None:
                return result
        except Exception as e:  # noqa: BLE001
            errors.append(f"gemini discovery: {str(e)[:200]}")

    if s.groq_key:
        try:
            out = extract_json(_groq_call(s, system, prompt, temperature))
            log.info("LLM: groq/%s ok", s.groq_model)
            return out
        except Exception as e:  # noqa: BLE001
            errors.append(f"groq: {str(e)[:200]}")
            log.warning("LLM groq failed: %s", str(e)[:200])

    if not (s.gemini_key or s.groq_key):
        raise LLMError("no LLM key configured (set GEMINI_API_KEY)")
    raise LLMError("all LLM providers failed: " + " | ".join(errors))
