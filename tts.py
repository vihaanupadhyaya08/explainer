"""Voiceover. edge-tts (free neural voices) -> gTTS fallback. Per-scene audio + word timings."""
from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass

from .config import Settings
from .util import ffprobe_duration, log, run_cmd


@dataclass
class Word:
    text: str
    start: float
    end: float


@dataclass
class SceneAudio:
    wav: str
    duration: float  # includes trailing pad
    words: list  # list[Word], times relative to scene start
    provider: str


# ----------------------------------------------------------------------------- timing helpers
def _weights(tokens: list[str]) -> list[float]:
    out = []
    for t in tokens:
        w = len(t) + 1.0
        if t.endswith((",", ";", ":")):
            w += 3
        elif t.endswith((".", "?", "!", "…")):
            w += 6
        out.append(w)
    return out


def proportional_words(tokens: list[str], start: float, end: float) -> list[Word]:
    if not tokens:
        return []
    end = max(end, start + 0.2 * len(tokens))
    ws = _weights(tokens)
    total = sum(ws)
    t = start
    out = []
    for tok, w in zip(tokens, ws):
        d = (end - start) * w / total
        out.append(Word(tok, t, t + d))
        t += d
    return out


def words_from_events(events: list[tuple[float, float, str]]) -> list[Word]:
    """Turn word- or sentence-level boundary events into per-word timings."""
    out: list[Word] = []
    for st, du, tx in events:
        toks = tx.split()
        if not toks:
            continue
        total = sum(len(t) for t in toks) or 1
        t = st
        for tok in toks:
            d = du * len(tok) / total
            out.append(Word(tok, t, t + d))
            t += d
    return out


def build_words(text: str, events: list, duration: float, tail: float) -> list[Word]:
    tokens = text.split()
    speech_end = max(0.3, duration - tail)
    words = words_from_events(events) if events else []
    ok = bool(words)
    if ok:
        count_ok = abs(len(words) - len(tokens)) <= max(2, int(0.15 * len(tokens)))
        span_ok = 0.5 * speech_end <= words[-1].end <= duration + 0.5
        ok = count_ok and span_ok
    if not ok:
        return proportional_words(tokens, 0.05, speech_end - 0.05)
    if len(words) == len(tokens):  # keep original punctuation for captions
        for w, tok in zip(words, tokens):
            w.text = tok
    prev = 0.0
    for w in words:  # monotonic + clamped
        w.start = min(max(w.start, prev), duration)
        w.end = min(max(w.end, w.start + 0.05), duration)
        prev = w.end
    return words


# ----------------------------------------------------------------------------- providers
def _edge(text: str, mp3: str, s: Settings) -> list[tuple[float, float, str]]:
    import edge_tts  # imported lazily so the rest of the project works without it

    async def go():
        try:
            comm = edge_tts.Communicate(
                text, s.tts_voice, rate=s.tts_rate, pitch=s.tts_pitch, boundary="WordBoundary"
            )
        except TypeError:  # older edge-tts without the boundary argument
            comm = edge_tts.Communicate(text, s.tts_voice, rate=s.tts_rate, pitch=s.tts_pitch)
        events = []
        with open(mp3, "wb") as f:
            async for chunk in comm.stream():
                kind = chunk.get("type")
                if kind == "audio":
                    f.write(chunk["data"])
                elif kind in ("WordBoundary", "SentenceBoundary"):
                    events.append((chunk["offset"] / 1e7, chunk["duration"] / 1e7, chunk["text"]))
        return events

    last: Exception | None = None
    for attempt in range(1, 5):
        try:
            events = asyncio.run(go())
            if os.path.getsize(mp3) < 2000:
                raise RuntimeError("edge-tts returned no audio")
            return events
        except Exception as e:  # noqa: BLE001
            last = e
            log.warning("edge-tts attempt %d failed: %s", attempt, str(e)[:200])
            time.sleep(2 * attempt)
    raise RuntimeError(f"edge-tts failed: {last}")


def _gtts(text: str, mp3: str, s: Settings) -> list:
    from gtts import gTTS

    last: Exception | None = None
    for attempt in range(1, 4):
        try:
            gTTS(text=text, lang=s.gtts_lang).save(mp3)
            if os.path.getsize(mp3) < 1000:
                raise RuntimeError("gTTS returned no audio")
            return []
        except Exception as e:  # noqa: BLE001
            last = e
            log.warning("gTTS attempt %d failed: %s", attempt, str(e)[:200])
            time.sleep(2 * attempt)
    raise RuntimeError(f"gTTS failed: {last}")


def _test_tone(text: str, mp3: str, s: Settings) -> list:
    d = max(1.0, len(text.split()) * 0.36)
    run_cmd([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"sine=frequency=330:duration={d:.2f}",
        "-c:a", "libmp3lame", "-q:a", "6", mp3,
    ])
    return []


PROVIDERS = {"edge": _edge, "gtts": _gtts, "test": _test_tone}


def synthesize(text: str, base: str, s: Settings, tail: float = 0.15) -> SceneAudio:
    mp3, wav = base + ".mp3", base + ".wav"
    chain = {"edge": ["edge", "gtts"], "gtts": ["gtts"], "test": ["test"]}.get(s.tts_provider, ["edge", "gtts"])
    events: list = []
    used = ""
    errors = []
    for prov in chain:
        try:
            events = PROVIDERS[prov](text, mp3, s)
            used = prov
            break
        except Exception as e:  # noqa: BLE001
            errors.append(f"{prov}: {str(e)[:200]}")
            log.warning("TTS provider %s failed, trying next", prov)
    if not used:
        raise RuntimeError("all TTS providers failed: " + " | ".join(errors))

    af = f"apad=pad_dur={tail}"
    if used == "gtts":
        af = f"atempo=1.08,{af}"
    run_cmd(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", mp3,
             "-ar", "44100", "-ac", "1", "-af", af, wav])
    dur = ffprobe_duration(wav)
    words = build_words(text, events if used == "edge" else [], dur, tail)
    return SceneAudio(wav=wav, duration=dur, words=words, provider=used)
