"""Research (Wikipedia) + script writing (LLM) + validation + no-LLM fallback."""
from __future__ import annotations

import re

from .config import Settings
from .llm import LLMError, generate_json
from .util import clean_narration, http, log

STOP = {
    "the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "is", "are", "was", "were",
    "why", "how", "what", "when", "who", "does", "do", "did", "with", "by", "at", "from", "that",
    "this", "it", "its", "as", "be", "can", "you", "your", "we", "our", "not", "no",
}


def wiki_context(search_term: str, max_chars: int = 3200) -> str:
    """Grounding facts from Wikipedia so the script is based on real text."""
    api = "https://en.wikipedia.org/w/api.php"
    try:
        r = http(
            "GET", api,
            params={"action": "query", "list": "search", "srsearch": search_term,
                    "format": "json", "srlimit": 1, "utf8": 1},
        ).json()
        hits = r.get("query", {}).get("search", [])
        if not hits:
            return ""
        title = hits[0]["title"]
        r2 = http(
            "GET", api,
            params={"action": "query", "prop": "extracts", "explaintext": 1, "exintro": 1,
                    "exchars": max_chars, "titles": title, "redirects": 1, "format": "json", "utf8": 1},
        ).json()
        pages = r2.get("query", {}).get("pages", {})
        text = next(iter(pages.values()), {}).get("extract", "") or ""
        text = re.sub(r"\s+", " ", text).strip()
        log.info("research: Wikipedia '%s' (%d chars)", title, len(text))
        return text
    except Exception as e:  # noqa: BLE001
        log.warning("research failed: %s", str(e)[:160])
        return ""


SYSTEM = (
    "You are a scriptwriter for factual, high-retention YouTube Shorts. You write tight, "
    "spoken-word narration that is accurate, vivid and never misleading."
)


def _prompt(s: Settings, topic: dict, context: str, recent_titles: list[str], feedback: str) -> str:
    ctx = context if context else "(none available - only use facts you are completely certain about)"
    recent = "\n".join(f"- {t}" for t in recent_titles[-15:]) or "(none)"
    fb = f"\n\nYour previous attempt was rejected: {feedback}\nFix exactly that and try again." if feedback else ""
    return f"""Write a YouTube Short script.

Topic: {topic['topic']}
Angle: {topic.get('angle') or '(your choice - find the most surprising true angle)'}
Channel niche: {s.niche}
Narration language: {s.language}

Reference facts (source of truth - never contradict):
\"\"\"{ctx}\"\"\"

Titles of our recent videos (make this one feel different):
{recent}

Requirements:
- Total narration {s.min_words + 15}-{s.max_words - 10} words (target about {s.target_words}), split into 9-12 scenes (a new picture every 5-7 seconds).
- Scene 1 is the hook: at most 14 words, a surprising claim or a curiosity gap. No greetings, no "hey guys", no "welcome".
- Plain spoken language, short sentences, one idea per scene, written to be heard. No emojis, hashtags, markdown, stage directions or sound effects. Write numbers the way they are spoken.
- Only state facts found in the reference or that you are certain are true. Never invent statistics, quotes, dates or names. If unsure, leave it out.
- Final scene: a satisfying payoff or twist that loops back to the hook, at most 18 words. Do not say "like and subscribe".
- The visuals must EXPLAIN what is being said, scene by scene. For every scene give:
  * "image_prompt": one vivid ENGLISH sentence describing a single illustration or photo that shows exactly what this scene's narration is about (the subject, what it is doing, the setting, a cutaway or close-up if it helps explain). Concrete and visual, e.g. "cutaway illustration of an octopus showing three glowing red hearts inside its body, deep blue ocean". No text, labels, logos, brands or real people's faces.
  * "visual": a 2-3 word ENGLISH stock-footage search query for the same subject (concrete, filmable, e.g. "octopus underwater", "microscope cells").
  * "label": a 1-3 word on-screen callout with the key term or number of the scene (e.g. "3 HEARTS", "BLUE BLOOD", "1,000 YEARS"), or "" if nothing fits.
- "title": at most 60 characters, curiosity-driven but accurate, no hashtags, not ALL CAPS.
- "description": 1-2 plain sentences summarising the video.
- "tags": 6-10 lowercase keywords.

Return JSON only, in exactly this shape:
{{"title": "...", "description": "...", "tags": ["..."], "scenes": [{{"narration": "...", "image_prompt": "...", "visual": "...", "label": "..."}}]}}{fb}"""


def validate(data: dict, s: Settings, strict: bool = True) -> dict:
    """Clean and check the model output. Raises ValueError with a message the model can act on."""
    scenes_in = data.get("scenes")
    if not isinstance(scenes_in, list) or not scenes_in:
        raise ValueError("'scenes' must be a non-empty list")
    scenes = []
    for i, sc in enumerate(scenes_in):
        if not isinstance(sc, dict):
            raise ValueError(f"scene {i + 1} is not an object")
        narration = clean_narration(str(sc.get("narration", "")))
        visual = clean_narration(str(sc.get("visual", ""))).lower()
        visual = re.sub(r"[^a-z0-9 ]", "", visual).strip()
        n = len(narration.split())
        if n == 0:
            continue
        if strict and n > 45:
            raise ValueError(f"scene {i + 1} is too long ({n} words); max 40 words per scene")
        if narration[-1] not in ".!?…\"'":
            narration += "."
        image_prompt = clean_narration(str(sc.get("image_prompt", "")))[:320]
        label = clean_narration(str(sc.get("label", ""))).strip(" .\"'")
        label = " ".join(label.split()[:4])[:26]
        scenes.append({
            "narration": narration,
            "visual": visual or "nature landscape",
            "image_prompt": image_prompt or visual or "nature landscape",
            "label": label,
        })
    total = sum(len(x["narration"].split()) for x in scenes)
    if strict:
        if not (4 <= len(scenes) <= 12):
            raise ValueError(f"need 4-12 scenes, got {len(scenes)}")
        if total < s.min_words:
            raise ValueError(f"narration too short ({total} words); need at least {s.min_words + 15}")
        if total > s.max_words:
            raise ValueError(f"narration too long ({total} words); need at most {s.max_words - 10}")
    title = clean_narration(str(data.get("title", ""))).strip(" .\"'")
    if not title:
        raise ValueError("missing title")
    if len(title) > 70:
        title = title[:70].rsplit(" ", 1)[0].rstrip(",;:-")
    desc = clean_narration(str(data.get("description", ""))) or title
    tags_in = data.get("tags") if isinstance(data.get("tags"), list) else []
    tags = []
    for t in tags_in:
        t = re.sub(r"[^\w \-]", "", str(t).lower()).strip()
        if t and t not in tags and len(t) <= 30:
            tags.append(t)
    return {"title": title, "description": desc, "tags": tags[:12], "scenes": scenes, "words": total}


def _keywords(topic: str, n: int = 3) -> str:
    ws = [w for w in re.findall(r"[A-Za-z0-9]+", topic.lower()) if w not in STOP]
    return " ".join(ws[:n]) or "abstract background"


def fallback_script(topic: dict, context: str, s: Settings) -> dict:
    """Used only when no LLM works: narrate the Wikipedia intro."""
    text = re.sub(r"\s*\([^)]*\)", "", context)
    sents = [clean_narration(x) for x in re.split(r"(?<=[.!?])\s+", text)]
    sents = [x for x in sents if 6 <= len(x.split()) <= 32][:7]
    if len(sents) < 3:
        raise RuntimeError("no LLM available and not enough research text for a fallback script")
    kw = _keywords(topic["topic"])
    variants = [kw, f"{kw} close up", "nature landscape", "city skyline", "abstract light", "galaxy stars", "ocean waves", "library books"]
    scenes = [{"narration": f"Here is something fascinating about {topic['topic']}.", "visual": kw,
               "image_prompt": topic["topic"]}]
    for i, sent in enumerate(sents):
        scenes.append({"narration": sent, "visual": variants[(i + 1) % len(variants)],
                       "image_prompt": f"{topic['topic']}: {sent[:140]}"})
    data = {
        "title": topic["topic"][:60],
        "description": sents[0],
        "tags": [w for w in re.findall(r"[a-z0-9]+", topic["topic"].lower()) if w not in STOP][:8],
        "scenes": scenes,
    }
    return validate(data, s, strict=False)


def make_script(s: Settings, topic: dict, context: str, recent_titles: list[str]) -> dict:
    feedback = ""
    for attempt in range(1, 4):
        try:
            raw = generate_json(s, SYSTEM, _prompt(s, topic, context, recent_titles, feedback), temperature=0.85)
            script = validate(raw, s, strict=True)
            log.info("script ok on attempt %d: %d words, %d scenes", attempt, script["words"], len(script["scenes"]))
            return script
        except LLMError as e:
            log.warning("LLM unavailable for scripting: %s", str(e)[:200])
            break
        except ValueError as e:
            feedback = str(e)
            log.warning("script attempt %d rejected: %s", attempt, feedback)
    log.warning("falling back to a research-based script")
    return fallback_script(topic, context, s)
