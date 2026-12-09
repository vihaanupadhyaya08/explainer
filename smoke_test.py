"""Offline smoke test: no API keys or internet needed.

Renders a real 1080x1920 video using synthetic audio and test visuals (video, photo and gradient
paths), then checks resolution, audio track and duration. Run:  python tests/smoke_test.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ["TTS_PROVIDER"] = "test"
os.environ["VISUALS_PROVIDER"] = "test"

from autopilot import config, script as script_mod, tts, youtube  # noqa: E402
from autopilot.llm import extract_json  # noqa: E402
from autopilot.main import build_video  # noqa: E402
from autopilot.topics import is_duplicate  # noqa: E402
from autopilot.util import clean_narration  # noqa: E402

SCRIPT = {
    "title": "Why octopuses have three hearts",
    "description": "Two hearts feed the gills and one feeds the body.",
    "tags": ["octopus", "ocean", "biology", "facts", "science", "animals"],
    "scenes": [
        {"narration": "An octopus has three hearts, and one of them stops when it swims.", "visual": "octopus underwater", "image_prompt": "illustration for scene 1", "label": "3 HEARTS"},
        {"narration": "Two hearts pump blood through the gills, where it picks up oxygen.", "visual": "ocean waves", "image_prompt": "illustration for scene 2", "label": "2 FOR GILLS"},
        {"narration": "The third heart sends that oxygen-rich blood around the rest of the body.", "visual": "coral reef", "image_prompt": "illustration for scene 3", "label": "1 FOR BODY"},
        {"narration": "Its blood is blue, because it carries oxygen with copper instead of iron.", "visual": "blue water", "image_prompt": "illustration for scene 4", "label": "BLUE BLOOD"},
        {"narration": "When the octopus swims, the main heart pauses, which is why it prefers crawling.", "visual": "sea floor", "image_prompt": "illustration for scene 5", "label": "MAIN HEART PAUSES"},
        {"narration": "So the three hearts are brilliant, but swimming is exhausting.", "visual": "deep ocean", "image_prompt": "illustration for scene 6", "label": ""},
    ],
}


def probe(path: str) -> dict:
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
        capture_output=True, text=True, check=True,
    )
    return json.loads(p.stdout)


def test_helpers():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('noise {"a": [1,2]} trailing') == {"a": [1, 2]}
    
    assert is_duplicate("Why octopuses have three hearts", ["why octopuses have three hearts!"])
    assert not is_duplicate("Black holes", ["Why octopuses have three hearts"])
    assert "°" not in clean_narration("It is 100°C 🔥 hot **really**") and "🔥" not in clean_narration("hot 🔥")

    s = config.load()
    v = script_mod.validate({**SCRIPT, "scenes": SCRIPT["scenes"] * 2}, s, strict=True)
    assert s.min_words <= v["words"] <= s.max_words and len(v["scenes"]) == 12
    try:
        script_mod.validate({**SCRIPT, "scenes": SCRIPT["scenes"] * 3}, s, strict=True)
        raise AssertionError("over-long script should be rejected")
    except ValueError:
        pass
    try:
        script_mod.validate({**SCRIPT, "scenes": SCRIPT["scenes"][:2]}, s, strict=True)
        raise AssertionError("short script should be rejected")
    except ValueError:
        pass

    meta = youtube.build_metadata(v, s)
    assert meta["title"].endswith("#Shorts") and len(meta["title"]) <= 100
    assert "#Shorts" in meta["description"]

    words = tts.build_words("Hello there, world.", [], 2.0, 0.15)
    assert len(words) == 3 and words[0].start < words[-1].end <= 2.0
    sentence_events = [(0.1, 1.5, "Hello there, world.")]
    words = tts.build_words("Hello there, world.", sentence_events, 2.0, 0.15)
    assert [w.text for w in words] == ["Hello", "there,", "world."]
    print("helpers OK")


def test_render():
    s = config.load()
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(os.environ.get("OUT_DIR", str(ROOT / "out")), "selftest.mp4")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        info = build_video(s, script_mod.validate(SCRIPT, s, strict=False), os.path.join(tmp, "work"), out)
        data = probe(out)
        v = next(x for x in data["streams"] if x["codec_type"] == "video")
        a = [x for x in data["streams"] if x["codec_type"] == "audio"]
        assert (v["width"], v["height"]) == (1080, 1920), v
        assert a, "no audio stream"
        dur = float(data["format"]["duration"])
        assert 8 < dur < 60 and abs(dur - info["duration"]) < 0.5, dur
        print(f"render OK: {v['width']}x{v['height']}, {dur:.1f}s, audio={a[0]['codec_name']} -> {out}")


if __name__ == "__main__":
    test_helpers()
    test_render()
    print("ALL SMOKE TESTS PASSED")
