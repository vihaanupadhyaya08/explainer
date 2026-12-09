"""Find a topic automatically.

Gathers fresh candidates from free, key-less sources (Hacker News, Wikipedia most-read,
Wikipedia "on this day", Google Trends), then lets the LLM pick the one that best fits
the channel niche and hasn't been covered. Falls back to a built-in evergreen list.
"""
from __future__ import annotations

import difflib
import random
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from .config import Settings
from .llm import LLMError, generate_json
from .util import http, log, norm_key

EVERGREEN = [
    "Why octopuses have three hearts",
    "How tardigrades survive in space",
    "Why the sky is blue but sunsets are red",
    "How honey never spoils",
    "What happens inside a black hole",
    "Why we dream and what it does for the brain",
    "How bees communicate by dancing",
    "The Great Emu War",
    "Why Venus spins backwards",
    "How the Library of Alexandria really declined",
    "What a day on Mars feels like",
    "How lightning picks where to strike",
    "Why cats purr",
    "The mystery of the Voynich manuscript",
    "How vaccines trained the immune system for the first time",
    "Why time seems to speed up as we age",
    "The Dunning-Kruger effect explained",
    "How the first computer bug was a real moth",
    "Why Pluto is no longer a planet",
    "How deep the ocean really goes",
    "Why the Roman Empire built roads that last 2000 years",
    "How GPS needs Einstein's relativity",
    "The strange biology of mantis shrimp",
    "How the Great Pyramid was aligned so precisely",
    "Why bananas are slightly radioactive",
    "How crows recognize human faces",
    "The Kardashev scale of civilizations",
    "Why we get goosebumps",
    "How the Hubble Space Telescope fixed its blurry vision",
    "The Franklin expedition mystery",
    "Why Antarctica is technically a desert",
    "How memory palaces work",
    "The Tunguska event",
    "How sharks existed before trees",
    "What the Goldilocks zone really means",
    "How the placebo effect works even when you know",
    "Why the Dead Sea keeps you afloat",
    "How the human eye sees colour",
    "The Fermi paradox in one minute",
    "How whales fertilize the ocean",
]

_WIKI_SKIP = (
    "Main_Page", "Special:", "Wikipedia:", "Portal:", "Help:", "File:", "Category:",
    "Template:", "Talk:", "User:", "-", "Deaths_in", "List_of",
)


def _hackernews(limit: int = 30) -> list[str]:
    r = http("GET", "https://hn.algolia.com/api/v1/search", params={"tags": "front_page", "hitsPerPage": limit})
    return [h["title"] for h in r.json().get("hits", []) if h.get("title")]


def _wikipedia_top(limit: int = 30) -> list[str]:
    for days in (1, 2, 3):
        d = datetime.now(timezone.utc) - timedelta(days=days)
        url = f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia/all-access/{d:%Y/%m/%d}"
        try:
            items = http("GET", url, retries=2).json()["items"][0]["articles"]
        except Exception:  # noqa: BLE001
            continue
        out = []
        for a in items:
            name = a.get("article", "")
            if not name or name.startswith(_WIKI_SKIP):
                continue
            out.append(name.replace("_", " "))
            if len(out) >= limit:
                break
        if out:
            return out
    return []


def _on_this_day(limit: int = 14) -> list[str]:
    d = datetime.now(timezone.utc)
    url = f"https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/events/{d:%m}/{d:%d}"
    events = http("GET", url).json().get("events", [])
    random.shuffle(events)
    out = []
    for e in events[:limit]:
        text = (e.get("text") or "").strip()
        if text:
            out.append(f"On this day in {e.get('year')}: {text[:160]}")
    return out


def _google_trends(geo: str, limit: int = 20) -> list[str]:
    r = http("GET", "https://trends.google.com/trending/rss", params={"geo": geo})
    root = ET.fromstring(r.content)
    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        hint = ""
        for child in item:
            if child.tag.endswith("news_item_title") and child.text:
                hint = child.text.strip()
                break
        out.append(f"{title} ({hint[:100]})" if hint else title)
        if len(out) >= limit:
            break
    return out


def gather_candidates(s: Settings) -> list[dict]:
    sources = [
        ("wikipedia-trending", _wikipedia_top),
        ("on-this-day", _on_this_day),
        ("hacker-news", _hackernews),
        ("google-trends", lambda: _google_trends(s.trend_geo)),
    ]
    cands: list[dict] = []
    for name, fn in sources:
        try:
            items = fn()
            log.info("topic source %-18s -> %d items", name, len(items))
            cands += [{"title": t, "source": name} for t in items]
        except Exception as e:  # noqa: BLE001
            log.warning("topic source %s failed: %s", name, str(e)[:160])
    return cands


def is_duplicate(topic: str, recent: list[str]) -> bool:
    k = norm_key(topic)
    for r in recent:
        rk = norm_key(r)
        if not rk:
            continue
        if k == rk or difflib.SequenceMatcher(None, k, rk).ratio() >= 0.82:
            return True
    return False


SYSTEM = (
    "You are the editor of a successful YouTube Shorts channel. You pick topics that are "
    "factual, fascinating, specific and safe for all audiences."
)


def _llm_pick(s: Settings, cands: list[dict], recent: list[str], avoid: list[str]) -> dict:
    pool = cands[:]
    random.shuffle(pool)
    lines = "\n".join(f"- [{c['source']}] {c['title']}" for c in pool[:55]) or "(none available)"
    recent_txt = "\n".join(f"- {t}" for t in recent[-40:]) or "(none yet)"
    avoid_txt = ""
    if avoid:
        avoid_txt = "\nAlso rejected just now (do not pick): " + "; ".join(avoid)
    prompt = f"""Channel niche: {s.niche}
Narration language: {s.language}

Candidate headlines from the internet today (inspiration only; many are irrelevant, news-y or sensitive):
{lines}

Topics already covered (never repeat or closely paraphrase):
{recent_txt}{avoid_txt}

Task: choose ONE topic for a ~60-second educational Short.
Rules:
- It must fit the niche. You may pick a candidate OR invent a better evergreen topic.
- Prefer a specific, concrete, surprising angle over a broad subject
  (good: "Why octopuses have three hearts"; bad: "Octopuses").
- It must be factual and explainable accurately in about 120 words.
- Avoid: recent deaths, tragedies, crime, partisan politics, medical or financial advice,
  explicit content, unverified rumours, anything defamatory about real people.

Return JSON only:
{{"topic": "short topic title", "angle": "one sentence: the hook / surprising angle", "search_term": "best Wikipedia article title for the facts"}}"""
    return generate_json(s, SYSTEM, prompt, temperature=1.0)


def pick_topic(s: Settings, recent: list[str]) -> dict:
    cands = gather_candidates(s)
    avoid: list[str] = []
    for attempt in range(3):
        try:
            out = _llm_pick(s, cands, recent, avoid)
            topic = str(out.get("topic", "")).strip()
            if not topic:
                raise ValueError("empty topic")
            if is_duplicate(topic, recent):
                log.info("LLM picked a duplicate topic (%s); retrying", topic)
                avoid.append(topic)
                continue
            return {
                "topic": topic,
                "angle": str(out.get("angle", "")).strip(),
                "search_term": str(out.get("search_term", "")).strip() or topic,
            }
        except LLMError as e:
            log.warning("LLM unavailable for topic selection: %s", str(e)[:200])
            break
        except Exception as e:  # noqa: BLE001
            log.warning("topic pick attempt %d failed: %s", attempt + 1, str(e)[:200])

    # ---- no-LLM fallback ----
    log.info("Using fallback topic selection")
    pool = [
        c["title"]
        for c in cands
        if c["source"] in ("wikipedia-trending", "hacker-news") and not is_duplicate(c["title"], recent)
    ]
    random.shuffle(pool)
    ever = [t for t in EVERGREEN if not is_duplicate(t, recent)]
    random.shuffle(ever)
    choice = (ever or pool or EVERGREEN)[0]
    return {"topic": choice, "angle": "", "search_term": choice}
