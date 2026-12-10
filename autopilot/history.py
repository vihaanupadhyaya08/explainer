"""Tiny JSON history committed back to the repo so topics never repeat."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATH = Path(os.environ.get("HISTORY_PATH") or ROOT / "data" / "history.json")
KEEP = 400


def load() -> dict:
    try:
        data = json.loads(PATH.read_text("utf-8"))
        if isinstance(data, dict) and isinstance(data.get("videos"), list):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"videos": []}


def save(h: dict) -> None:
    h["videos"] = h["videos"][-KEEP:]
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(h, indent=2, ensure_ascii=False) + "\n", "utf-8")


def add(h: dict, topic: str, title: str, video_id: str) -> None:
    now = datetime.now(timezone.utc)
    h["videos"].append(
        {
            "date": now.strftime("%Y-%m-%d"),
            "time": now.strftime("%H:%M:%SZ"),
            "topic": topic,
            "title": title,
            "video_id": video_id,
        }
    )


def todays_count(h: dict) -> int:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return sum(1 for v in h["videos"] if v.get("date") == today)


def recent_topics(h: dict, n: int = 60) -> list[str]:
    return [v.get("topic", "") for v in h["videos"][-n:] if v.get("topic")]


def recent_titles(h: dict, n: int = 30) -> list[str]:
    return [v.get("title", "") for v in h["videos"][-n:] if v.get("title")]
