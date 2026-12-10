"""Visuals per scene: Pexels portrait video -> Pexels photo (Ken Burns) -> animated gradient."""
from __future__ import annotations

import os
import random
import time
import urllib.parse
from dataclasses import dataclass

from .config import Settings
from .util import download, http, log, run_cmd


@dataclass
class Visual:
    kind: str  # video | image | gradient
    path: str | None
    seed: int = 0
    note: str = ""


STYLE = ("cinematic educational illustration, highly detailed, dramatic lighting, rich colours, "
         "vertical 9:16 composition, sharp focus, no text, no letters, no watermark")


class VisualProvider:
    def __init__(self, s: Settings, workdir: str):
        self.s = s
        self.workdir = workdir
        self.used_videos: set[int] = set()
        self.used_photos: set[int] = set()
        self.auth = {"Authorization": s.pexels_key} if s.pexels_key else {}
        self.seed = random.randint(1, 900_000)
        self._last_ai = 0.0

    # ------------------------------------------------------------------ public
    def get(self, scene: dict, idx: int, dur: float) -> Visual:
        prov = self.s.visuals_provider
        if prov == "test":
            return self._test_asset(idx)
        if prov != "pexels":
            return Visual("gradient", None, seed=idx)
        order = ["stock", "ai"] if self.s.visual_style == "stock" else ["ai", "stock"]
        for step in order:
            v = self._ai(scene, idx) if step == "ai" else self._stock(scene["visual"], idx)
            if v:
                return v
        log.warning("scene %d visual: every source failed, using gradient", idx + 1)
        return Visual("gradient", None, seed=idx)

    # ------------------------------------------------------------------ stock
    def _stock(self, query: str, idx: int) -> Visual | None:
        if not self.auth:
            return None
        words = query.split()
        queries = [query]
        if len(words) > 1:
            queries += [" ".join(words[:2]), words[-1]]
        for q in dict.fromkeys(queries):
            try:
                v = self._video(q, idx) or self._photo(q, idx)
                if v:
                    log.info("scene %d visual: stock %s '%s'", idx + 1, v.kind, q)
                    return v
            except Exception as e:  # noqa: BLE001
                log.warning("pexels query '%s' failed: %s", q, str(e)[:160])
        return None

    # ------------------------------------------------------------------ AI illustration (Pollinations)
    def _ai(self, scene: dict, idx: int) -> Visual | None:
        prompt = f"{scene.get('image_prompt') or scene['visual']}. {STYLE}"[:600]
        enc = urllib.parse.quote(prompt, safe="")
        q = f"width=1080&height=1920&model={urllib.parse.quote(self.s.image_model)}&nologo=true&seed={self.seed + idx}"
        key = self.s.pollinations_key
        if key:
            attempts = [(f"https://gen.pollinations.ai/image/{enc}?{q}", {"Authorization": f"Bearer {key}"}, 2.0)]
        else:
            attempts = []
        # anonymous legacy endpoint (throttled to ~1 request / 15 s)
        attempts.append((f"https://image.pollinations.ai/prompt/{enc}?{q}", {}, 16.0))
        dest = os.path.join(self.workdir, f"ai{idx:02d}.jpg")
        for url, headers, gap in attempts:
            for attempt in range(2):
                wait = gap - (time.time() - self._last_ai)
                if wait > 0:
                    time.sleep(wait)
                self._last_ai = time.time()
                try:
                    download(url, dest, headers=headers, max_mb=15, retries=1)
                    with open(dest, "rb") as f:
                        head = f.read(12)
                    if not (head.startswith(b"\xff\xd8") or head.startswith(b"\x89PNG") or head[:4] == b"RIFF"):
                        raise RuntimeError("response was not an image")
                    log.info("scene %d visual: AI illustration", idx + 1)
                    return Visual("image", dest, note="ai")
                except Exception as e:  # noqa: BLE001
                    log.warning("AI image attempt failed (%s): %s", url.split("/")[2], str(e)[:140])
        return None

    # ------------------------------------------------------------------ pexels
    def _video(self, q: str, idx: int) -> Visual | None:
        r = http(
            "GET", "https://api.pexels.com/videos/search",
            params={"query": q, "orientation": "portrait", "size": "medium", "per_page": 15},
            headers=self.auth,
        ).json()
        vids = [v for v in r.get("videos", []) if v["id"] not in self.used_videos and v.get("duration", 0) >= 3]
        if not vids:
            return None
        v = random.choice(vids[:6])
        files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("width") and f.get("height")]
        if not files:
            return None
        portrait = [f for f in files if f["height"] >= f["width"]] or files
        tiers = [
            [f for f in portrait if 1800 <= f["height"] <= 2600],
            [f for f in portrait if 1280 <= f["height"] < 1800],
        ]
        pool = next((t for t in tiers if t), None)
        pick = min(pool, key=lambda f: f["height"]) if pool else max(portrait, key=lambda f: f["height"])
        dest = os.path.join(self.workdir, f"clip{idx:02d}.mp4")
        download(pick["link"], dest, max_mb=60)
        self.used_videos.add(v["id"])
        return Visual("video", dest, note=f"pexels:{v['id']}")

    def _photo(self, q: str, idx: int) -> Visual | None:
        r = http(
            "GET", "https://api.pexels.com/v1/search",
            params={"query": q, "orientation": "portrait", "per_page": 15},
            headers=self.auth,
        ).json()
        photos = [p for p in r.get("photos", []) if p["id"] not in self.used_photos]
        if not photos:
            return None
        p = random.choice(photos[:6])
        urls = [
            p["src"]["original"] + "?auto=compress&cs=tinysrgb&fit=crop&w=1080&h=1920",
            p["src"].get("portrait", p["src"]["large"]),
        ]
        dest = os.path.join(self.workdir, f"photo{idx:02d}.jpg")
        for u in urls:
            try:
                download(u, dest, max_mb=25)
                self.used_photos.add(p["id"])
                return Visual("image", dest, note=f"pexels-photo:{p['id']}")
            except Exception as e:  # noqa: BLE001
                log.warning("photo download failed (%s): %s", u[:60], str(e)[:120])
        return None

    # ------------------------------------------------------------------ self-test assets
    def _test_asset(self, idx: int) -> Visual:
        k = idx % 3
        if k == 0:
            dest = os.path.join(self.workdir, f"test{idx:02d}.mp4")
            run_cmd(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                     "testsrc2=s=720x1280:r=30:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", dest])
            return Visual("video", dest)
        if k == 1:
            dest = os.path.join(self.workdir, f"test{idx:02d}.png")
            run_cmd(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                     "testsrc2=s=1200x1600:d=1", "-frames:v", "1", dest])
            return Visual("image", dest)
        return Visual("gradient", None, seed=idx)
