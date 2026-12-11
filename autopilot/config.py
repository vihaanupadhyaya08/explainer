"""All settings come from environment variables (GitHub secrets / variables).

Empty values are treated as "not set", so unset GitHub variables fall back to defaults.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def env(name: str, default: str = "") -> str:
    v = os.environ.get(name)
    if v is None:
        return default
    v = v.strip()
    return v if v else default


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name, str(default)))
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    try:
        return float(env(name, str(default)))
    except ValueError:
        return default


def env_bool(name: str, default: bool = False) -> bool:
    v = env(name, "")
    if not v:
        return default
    return v.lower() in ("1", "true", "yes", "on")


DEFAULT_NICHE = (
    "mind-blowing science, space, technology, nature, history and psychology facts "
    "that make people say 'wow, I never knew that'"
)


@dataclass(frozen=True)
class Settings:
    # --- content ---
    niche: str = DEFAULT_NICHE
    language: str = "English"
    trend_geo: str = "US"
    topic_override: str = ""
    videos_per_day: int = 1
    dry_run: bool = False
    min_words: int = 120
    max_words: int = 175
    target_words: int = 150

    # --- voice ---
    tts_provider: str = "edge"  # edge | gtts | test
    tts_voice: str = "en-US-ChristopherNeural"
    tts_rate: str = "+6%"
    tts_pitch: str = "+0Hz"
    gtts_lang: str = "en"

    # --- visuals / captions ---
    visuals_provider: str = "pexels"  # pexels | gradient | test
    font_name: str = "DejaVu Sans"
    visual_style: str = "ai"  # ai = AI illustration per scene (stock as backup) | stock = Pexels first
    image_model: str = "flux"
    caption_uppercase: bool = True

    # --- YouTube ---
    privacy: str = "public"  # public | unlisted | private
    category_id: str = "27"  # 27 = Education
    synthetic_media: bool = False
    ai_disclosure: str = "Script and narration were created with AI tools. Stock footage from Pexels."

    # --- API keys ---
    gemini_key: str = ""
    gemini_models: tuple = (
        "gemini-flash-latest",
        "gemini-flash-lite-latest",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
    )
    groq_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    pexels_key: str = ""
    pollinations_key: str = ""
    pixabay_key: str = ""
    yt_client_id: str = ""
    yt_client_secret: str = ""
    yt_refresh_token: str = ""

    # --- clipper (Drive video -> Shorts) ---
    drive_url: str = ""
    drive_music_url: str = ""
    clips_per_run: int = 3
    clip_min: int = 25
    clip_max: int = 60
    music_volume: float = 0.10
    whisper_model: str = "base"
    whisper_lang: str = ""
    reframe: str = "blur"  # blur = whole frame over blurred backdrop | crop = fill the screen
    max_clips_per_source: int = 12
    clip_disclosure: str = "Highlight clip, auto-selected and captioned."

    # --- paths ---
    out_dir: str = "out"
    work_dir: str = "work"

    @property
    def has_youtube_creds(self) -> bool:
        return bool(self.yt_client_id and self.yt_client_secret and self.yt_refresh_token)


def load() -> Settings:
    models = [m.strip() for m in env("GEMINI_MODELS", "").split(",") if m.strip()]
    kwargs = {}
    if models:
        kwargs["gemini_models"] = tuple(models)
    privacy = env("PRIVACY_STATUS", "public").lower()
    if privacy not in ("public", "unlisted", "private"):
        privacy = "public"
    return Settings(
        niche=env("NICHE", DEFAULT_NICHE),
        language=env("LANGUAGE", "English"),
        trend_geo=env("TREND_GEO", "US").upper(),
        topic_override=env("TOPIC", ""),
        videos_per_day=max(1, env_int("VIDEOS_PER_DAY", 1)),
        dry_run=env_bool("DRY_RUN", False),
        tts_provider=env("TTS_PROVIDER", "edge").lower(),
        tts_voice=env("TTS_VOICE", "en-US-ChristopherNeural"),
        tts_rate=env("TTS_RATE", "+6%"),
        tts_pitch=env("TTS_PITCH", "+0Hz"),
        gtts_lang=env("GTTS_LANG", "en"),
        visuals_provider=env("VISUALS_PROVIDER", "pexels").lower(),
        font_name=env("FONT_NAME", "DejaVu Sans"),
        visual_style=env("VISUAL_STYLE", "ai").lower(),
        image_model=env("IMAGE_MODEL", "flux"),
        caption_uppercase=env_bool("CAPTION_UPPERCASE", True),
        privacy=privacy,
        category_id=env("YT_CATEGORY_ID", "27"),
        synthetic_media=env_bool("SYNTHETIC_MEDIA", False),
        ai_disclosure=env(
            "AI_DISCLOSURE",
            "Script and narration were created with AI tools. Stock footage from Pexels.",
        ),
        gemini_key=env("GEMINI_API_KEY"),
        groq_key=env("GROQ_API_KEY"),
        groq_model=env("GROQ_MODEL", "llama-3.3-70b-versatile"),
        pexels_key=env("PEXELS_API_KEY"),
        pollinations_key=env("POLLINATIONS_API_KEY"),
        pixabay_key=env("PIXABAY_API_KEY"),
        yt_client_id=env("YT_CLIENT_ID"),
        yt_client_secret=env("YT_CLIENT_SECRET"),
        yt_refresh_token=env("YT_REFRESH_TOKEN"),
        drive_url=env("DRIVE_URL"),
        drive_music_url=env("DRIVE_MUSIC_URL"),
        clips_per_run=max(1, env_int("CLIPS_PER_RUN", 3)),
        clip_min=env_int("CLIP_MIN_SECONDS", 25),
        clip_max=env_int("CLIP_MAX_SECONDS", 60),
        music_volume=env_float("MUSIC_VOLUME", 0.10),
        whisper_model=env("WHISPER_MODEL", "base"),
        whisper_lang=env("WHISPER_LANG", ""),
        reframe=env("REFRAME", "blur").lower(),
        max_clips_per_source=env_int("MAX_CLIPS_PER_SOURCE", 12),
        clip_disclosure=env("CLIP_DISCLOSURE", "Highlight clip, auto-selected and captioned."),
        out_dir=env("OUT_DIR", "out"),
        work_dir=env("WORK_DIR", "work"),
        **kwargs,
    )
