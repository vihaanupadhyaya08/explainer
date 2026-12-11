"""Entry point:  python -m autopilot.main [--dry-run] [--topic "..."] [--force]"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import shutil
import sys

from . import config, history, script as script_mod, topics, tts, youtube
from .render import SceneAssets, render
from .util import log, setup_logging
from .visuals import VisualProvider


def build_video(s: config.Settings, script: dict, workdir: str, out_path: str) -> dict:
    """script -> narration + visuals -> final mp4. Used by main and by the smoke test."""
    shutil.rmtree(workdir, ignore_errors=True)
    os.makedirs(workdir, exist_ok=True)
    vp = VisualProvider(s, workdir)
    assets = []
    n = len(script["scenes"])
    for i, sc in enumerate(script["scenes"]):
        audio = tts.synthesize(sc["narration"], os.path.join(workdir, f"voice{i:02d}"), s,
                               tail=0.55 if i == n - 1 else 0.15)
        visual = vp.get(sc, i, audio.duration)
        assets.append(SceneAssets(audio, visual, sc.get("label", "")))
        log.info("scene %d/%d ready: %.1fs via %s", i + 1, n, audio.duration, audio.provider)
    info = render(assets, workdir, out_path, s)
    info["credits"] = list(dict.fromkeys(a.visual.credit for a in assets if a.visual.credit))
    return info


def _summary(lines: list[str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="build the video but do not upload")
    ap.add_argument("--topic", default="", help="force a topic instead of auto-picking")
    ap.add_argument("--force", action="store_true", help="ignore the videos-per-day limit")
    args = ap.parse_args(argv)

    s = config.load()
    s = dataclasses.replace(
        s,
        dry_run=args.dry_run or s.dry_run,
        topic_override=args.topic or s.topic_override,
    )
    if not s.dry_run and not s.has_youtube_creds:
        log.error("YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN are not all set. "
                  "Add them as repository secrets (see README) or run with dry_run.")
        return 2

    hist = history.load()
    scheduled = os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    if scheduled and not args.force and not s.dry_run:
        done = history.todays_count(hist)
        if done >= s.videos_per_day:
            log.info("Already published %d/%d video(s) today (UTC) - nothing to do.", done, s.videos_per_day)
            _summary([f"Already published {done} video(s) today; skipped."])
            return 0

    # 1) topic
    if s.topic_override:
        topic = {"topic": s.topic_override, "angle": "", "search_term": s.topic_override}
        log.info("Topic (manual): %s", topic["topic"])
    else:
        topic = topics.pick_topic(s, history.recent_topics(hist))
        log.info("Topic: %s | angle: %s", topic["topic"], topic["angle"])

    # 2) research + script
    context = script_mod.wiki_context(topic["search_term"] or topic["topic"])
    script = script_mod.make_script(s, topic, context, history.recent_titles(hist))
    log.info("Title: %s", script["title"])

    # 3) voice + visuals + render
    os.makedirs(s.out_dir, exist_ok=True)
    out_path = os.path.join(s.out_dir, "short.mp4")
    info = build_video(s, script, s.work_dir, out_path)
    meta = youtube.build_metadata(script, s, info.get("credits"))
    with open(os.path.join(s.out_dir, "metadata.json"), "w", encoding="utf-8") as f:
        json.dump({"topic": topic, "script": script, "youtube": meta, "video": info}, f, indent=2, ensure_ascii=False)

    if info["duration"] > 175:
        log.warning("video is %.0fs - YouTube Shorts must be under 3 minutes", info["duration"])

    # 4) upload
    if s.dry_run:
        log.info("DRY RUN: skipping upload. Download the 'short-video' artifact to preview.")
        _summary([f"### Dry run complete", f"**{meta['title']}**", f"Topic: {topic['topic']}",
                  f"Length: {info['duration']:.0f}s", "Download the `short-video` artifact below to preview."])
        return 0

    vid = youtube.upload(out_path, meta, s)
    history.add(hist, topic["topic"], script["title"], vid)
    history.save(hist)
    url = f"https://youtube.com/shorts/{vid}"
    log.info("DONE: %s", url)
    _summary([f"### Published", f"**{meta['title']}**", url, f"Topic: {topic['topic']}", f"Length: {info['duration']:.0f}s"])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except youtube.YouTubeError as e:
        log.error("%s", e)
        sys.exit(1)
