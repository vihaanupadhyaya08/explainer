from __future__ import annotations

import logging
import re
import subprocess
import time
import unicodedata

import requests

log = logging.getLogger("autopilot")
UA = "yt-shorts-autopilot/1.0 (automated educational shorts; python-requests)"


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )


class HttpError(RuntimeError):
    def __init__(self, status: int, body: str, url: str):
        super().__init__(f"HTTP {status} from {url}: {body}")
        self.status = status
        self.body = body
        self.url = url


RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


def http(method: str, url: str, retries: int = 3, backoff: float = 2.0, timeout: float = 30, **kw):
    """requests wrapper: retries on network errors / 429 / 5xx, raises HttpError otherwise."""
    headers = dict(kw.pop("headers", None) or {})
    headers.setdefault("User-Agent", UA)
    err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            r = requests.request(method, url, headers=headers, timeout=timeout, **kw)
        except (requests.ConnectionError, requests.Timeout) as e:
            err = e
        else:
            if r.status_code < 400:
                return r
            err = HttpError(r.status_code, r.text[:600], url)
            if r.status_code not in RETRY_STATUS:
                raise err
        if attempt < retries:
            time.sleep(backoff * attempt)
    assert err is not None
    raise err


def download(url: str, dest: str, headers: dict | None = None, max_mb: int = 80, retries: int = 3) -> str:
    last: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            h = {"User-Agent": UA}
            h.update(headers or {})
            with requests.get(url, headers=h, stream=True, timeout=60) as r:
                if r.status_code >= 400:
                    raise HttpError(r.status_code, "", url)
                size = 0
                with open(dest, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1 << 16):
                        if not chunk:
                            continue
                        size += len(chunk)
                        if size > max_mb * 1024 * 1024:
                            raise RuntimeError(f"download too large (> {max_mb} MB): {url}")
                        f.write(chunk)
            if size < 5_000:
                raise RuntimeError(f"download too small ({size} bytes): {url}")
            return dest
        except Exception as e:  # noqa: BLE001
            last = e
            if attempt < retries:
                time.sleep(2 * attempt)
    assert last is not None
    raise last


def run_cmd(cmd: list[str], cwd: str | None = None) -> None:
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if p.returncode != 0:
        tail = (p.stderr or p.stdout or "")[-1800:]
        raise RuntimeError(f"command failed ({p.returncode}): {' '.join(cmd[:6])} ...\n{tail}")


def ffprobe_duration(path: str) -> float:
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
        capture_output=True,
        text=True,
    )
    try:
        return float(p.stdout.strip())
    except ValueError as e:
        raise RuntimeError(f"ffprobe could not read duration of {path}: {p.stderr[-300:]}") from e


def norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def clean_narration(text: str) -> str:
    """Make text safe/pleasant for a TTS voice and for on-screen captions."""
    t = text.replace("°", " degrees ").replace("—", ", ").replace("–", "-")
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"[*_`#~>\[\]{}|\\]", "", t)
    t = t.replace("️", "")
    t = "".join(ch for ch in t if unicodedata.category(ch) not in ("So", "Cs", "Cf", "Cc") or ch in " \n")
    t = re.sub(r"\s+", " ", t).strip()
    return t
