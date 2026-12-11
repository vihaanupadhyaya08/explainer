"""Assemble the final 1080x1920 Short with ffmpeg: scene clips + narration + burned-in captions."""
from __future__ import annotations

import os
from dataclasses import dataclass

from .config import Settings
from .tts import SceneAudio, Word
from .util import ffprobe_duration, log, run_cmd
from .visuals import Visual

W, H, FPS = 1080, 1920, 30
PALETTES = [
    ("0x0f2027", "0x2c5364"), ("0x1a1a2e", "0x533483"), ("0x141e30", "0x243b55"),
    ("0x232526", "0x414345"), ("0x2b1055", "0x7597de"), ("0x0f0c29", "0x302b63"),
]
FFMPEG = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
GRADE = "eq=brightness=-0.06:contrast=1.05:saturation=1.1"


@dataclass
class SceneAssets:
    audio: SceneAudio
    visual: Visual
    label: str = ""


# ----------------------------------------------------------------------------- scene clips
def _encode_opts(dur: float) -> list[str]:
    return ["-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-r", str(FPS), "-t", f"{dur:.3f}"]


def _scene_clip(v: Visual, dur: float, idx: int, out: str) -> None:
    frames = max(2, round(dur * FPS))
    if v.kind == "video":
        vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,"
              f"fps={FPS},{GRADE},format=yuv420p")
        run_cmd(FFMPEG + ["-stream_loop", "-1", "-i", v.path, "-vf", vf] + _encode_opts(dur) + [out])
        return
    if v.kind == "image":
        z = f"1+0.22*on/{frames}" if idx % 2 == 0 else f"1.22-0.22*on/{frames}"
        vf = (f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},"
              f"zoompan=z='{z}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d={frames}:s={W}x{H}:fps={FPS},"
              f"setsar=1,{GRADE},format=yuv420p")
        run_cmd(FFMPEG + ["-i", v.path, "-vf", vf] + _encode_opts(dur) + [out])
        return
    if v.kind == "image_fit":  # landscape photo: sharp copy on top of a blurred, zoomed copy of itself
        z = f"1+0.12*on/{frames}" if idx % 2 == 0 else f"1.12-0.12*on/{frames}"
        fc = (f"[0:v]split[a][b];"
              f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=40:6,eq=brightness=-0.15[bg];"
              f"[b]scale={W}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,"
              f"scale={W * 2}:{H * 2},zoompan=z='{z}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d={frames}:s={W}x{H}:fps={FPS},"
              f"setsar=1,{GRADE},format=yuv420p[v]")
        run_cmd(FFMPEG + ["-i", v.path, "-filter_complex", fc, "-map", "[v]"] + _encode_opts(dur) + [out])
        return
    c0, c1 = PALETTES[v.seed % len(PALETTES)]
    try:
        src = (f"gradients=s={W}x{H}:r={FPS}:d={dur:.3f}:c0={c0}:c1={c1}:x0=0:y0=0:x1={W}:y1={H}"
               f":speed=0.012:seed={v.seed + 7}")
        run_cmd(FFMPEG + ["-f", "lavfi", "-i", src] + _encode_opts(dur) + [out])
    except RuntimeError:
        src = f"color=c={c0}:s={W}x{H}:r={FPS}:d={dur:.3f}"
        run_cmd(FFMPEG + ["-f", "lavfi", "-i", src] + _encode_opts(dur) + [out])


# ----------------------------------------------------------------------------- captions (ASS)
def _ass_time(t: float) -> str:
    cs = int(round(max(0.0, t) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    sec, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{sec:02d}.{cs:02d}"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def chunk_words(words: list[Word], max_words: int = 3, max_chars: int = 16):
    cur: list[Word] = []
    chars = 0
    for w in words:
        cur.append(w)
        chars += len(w.text) + 1
        stripped = w.text.rstrip("\"')”’")
        hard = stripped.endswith((".", "?", "!", "…", ":", ";"))
        soft = stripped.endswith(",") and len(cur) >= 2
        if len(cur) >= max_words or chars >= max_chars or hard or soft:
            yield cur
            cur, chars = [], 0
    if cur:
        yield cur


def build_ass(timeline: list[tuple[float, SceneAudio, str]], path: str, s: Settings) -> int:
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{s.font_name},76,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,1,0,1,8,3,5,60,60,0,1
Style: Label,{s.font_name},64,&H00000000,&H00000000,&H0000E5FF,&H64000000,-1,0,0,0,100,100,2,0,3,16,4,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    # absolute word list
    absolute: list[Word] = []
    for offset, audio, _label in timeline:
        for w in audio.words:
            absolute.append(Word(w.text, offset + w.start, offset + w.end))
    chunks = list(chunk_words(absolute))
    lines = []
    for ci, chunk in enumerate(chunks):
        next_start = chunks[ci + 1][0].start if ci + 1 < len(chunks) else chunk[-1].end + 0.6
        shown = [(_esc(w.text).upper() if s.caption_uppercase else _esc(w.text)) for w in chunk]
        plain_len = max(1, len(" ".join(shown)))
        size = max(52, min(86, int(940 / (0.74 * plain_len))))
        for k, w in enumerate(chunk):
            start = w.start if k > 0 else min(w.start, chunk[0].start)
            if k + 1 < len(chunk):
                end = chunk[k + 1].start
            else:
                end = min(w.end + 0.25, next_start)
            end = max(end, start + 0.06)
            parts = []
            for j, txt in enumerate(shown):
                parts.append(r"{\c&H0000E5FF&}" + txt + r"{\c&H00FFFFFF&}" if j == k else txt)
            text = " ".join(parts)
            lines.append(
                f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Cap,,0,0,0,,"
                + r"{\an5\pos(" + f"{W // 2},{int(H * 0.62)}" + r")\fs" + str(size) + "}" + text
            )
    # on-screen key-term callouts (top of the frame, pop in, fade out)
    for offset, audio, label in timeline:
        text = _esc(label).strip().upper()
        if not text:
            continue
        start = offset + 0.2
        end = min(offset + audio.duration - 0.1, start + 3.4)
        if end - start < 0.8:
            continue
        size = max(44, min(84, int(820 / (0.8 * len(text)))))
        lines.append(
            f"Dialogue: 1,{_ass_time(start)},{_ass_time(end)},Label,,0,0,0,,"
            + r"{\an5\pos(" + f"{W // 2},{int(H * 0.17)}" + r")\fad(120,200)\fscx60\fscy60\t(0,180,\fscx100\fscy100)\fs" + str(size) + "}" + text
        )
    with open(path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(lines) + "\n")
    return len(lines)


# ----------------------------------------------------------------------------- main entry
def render(scenes: list[SceneAssets], workdir: str, out_path: str, s: Settings) -> dict:
    os.makedirs(workdir, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

    clip_paths, wav_paths, timeline = [], [], []
    t = 0.0
    for i, sc in enumerate(scenes):
        clip = os.path.join(workdir, f"scene{i:02d}.mp4")
        _scene_clip(sc.visual, sc.audio.duration, i, clip)
        clip_paths.append(clip)
        wav_paths.append(sc.audio.wav)
        timeline.append((t, sc.audio, sc.label))
        t += sc.audio.duration
    log.info("scene clips rendered (%.1fs total)", t)

    def concat_list(paths: list[str], name: str) -> str:
        p = os.path.join(workdir, name)
        with open(p, "w", encoding="utf-8") as f:
            for x in paths:
                f.write(f"file '{os.path.abspath(x)}'\n")
        return name

    run_cmd(FFMPEG + ["-f", "concat", "-safe", "0", "-i", concat_list(clip_paths, "video.txt"),
                      "-c", "copy", "video_raw.mp4"], cwd=workdir)
    run_cmd(FFMPEG + ["-f", "concat", "-safe", "0", "-i", concat_list(wav_paths, "audio.txt"),
                      "-c", "copy", "narration.wav"], cwd=workdir)

    n_events = build_ass(timeline, os.path.join(workdir, "captions.ass"), s)
    log.info("captions: %d highlight frames", n_events)

    run_cmd(
        FFMPEG + [
            "-i", "video_raw.mp4", "-i", "narration.wav",
            "-vf", "ass=captions.ass",
            "-af", "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-shortest",
            os.path.abspath(out_path),
        ],
        cwd=workdir,
    )
    dur = ffprobe_duration(out_path)
    size_mb = os.path.getsize(out_path) / 1e6
    log.info("final video: %.1fs, %.1f MB -> %s", dur, size_mb, out_path)
    return {"duration": dur, "size_mb": size_mb}
