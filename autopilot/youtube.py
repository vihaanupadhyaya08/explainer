"""YouTube Data API v3 upload using only `requests` (OAuth refresh token + resumable upload)."""
from __future__ import annotations

import os
import re
import time

import requests

from .config import Settings
from .util import HttpError, http, log

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"


class YouTubeError(RuntimeError):
    pass


def build_metadata(script: dict, s: Settings, credits: list[str] | None = None) -> dict:
    title = script["title"].strip()
    if "#shorts" not in title.lower() and len(title) + 8 <= 100:
        title += " #Shorts"
    hashtags = ["#Shorts"] + [
        "#" + re.sub(r"\W+", "", t.title()) for t in script["tags"][:3] if re.sub(r"\W+", "", t)
    ]
    parts = [script["description"].strip(), " ".join(hashtags)]
    if s.ai_disclosure:
        parts.append(s.ai_disclosure)
    if credits:
        parts.append("Image credits:\n" + "\n".join(credits[:8]))
    description = "\n\n".join(p for p in parts if p)[:4900]

    tags, total = [], 0
    for t in ["shorts"] + script["tags"]:
        if t in tags:
            continue
        if total + len(t) + 3 > 450:
            break
        tags.append(t)
        total += len(t) + 3
    return {"title": title[:100], "description": description, "tags": tags}


def access_token(s: Settings) -> str:
    try:
        r = http(
            "POST", TOKEN_URL,
            data={
                "client_id": s.yt_client_id,
                "client_secret": s.yt_client_secret,
                "refresh_token": s.yt_refresh_token,
                "grant_type": "refresh_token",
            },
            retries=3,
        )
    except HttpError as e:
        if "invalid_grant" in e.body:
            raise YouTubeError(
                "YouTube refresh token was rejected (invalid_grant). Most likely the Google OAuth app is still in "
                "'Testing' mode (tokens then expire after 7 days). Set the OAuth consent screen to 'In production', "
                "generate a NEW refresh token, and update the YT_REFRESH_TOKEN secret."
            ) from e
        raise YouTubeError(f"could not get a YouTube access token: {e}") from e
    return r.json()["access_token"]


def _start_session(token: str, size: int, meta: dict, s: Settings) -> str:
    body = {
        "snippet": {
            "title": meta["title"],
            "description": meta["description"],
            "tags": meta["tags"],
            "categoryId": s.category_id,
        },
        "status": {
            "privacyStatus": s.privacy,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": s.synthetic_media,
        },
    }
    try:
        r = http(
            "POST", UPLOAD_URL,
            params={"uploadType": "resumable", "part": "snippet,status"},
            json=body,
            headers={
                "Authorization": f"Bearer {token}",
                "X-Upload-Content-Length": str(size),
                "X-Upload-Content-Type": "video/mp4",
            },
            retries=3,
        )
    except HttpError as e:
        low = e.body.lower()
        if "quotaexceeded" in low or "uploadlimitexceeded" in low:
            raise YouTubeError("YouTube upload quota/limit reached for today; it will retry on the next run.") from e
        if e.status in (401, 403):
            raise YouTubeError(
                f"YouTube rejected the upload request ({e.status}). Check that the YouTube Data API v3 is enabled, "
                f"the token has the youtube.upload scope, and the channel is verified. Details: {e.body[:300]}"
            ) from e
        raise YouTubeError(f"could not start the upload: {e}") from e
    loc = r.headers.get("Location")
    if not loc:
        raise YouTubeError("YouTube did not return an upload session URL")
    return loc


def _send(session_url: str, path: str, token: str) -> dict:
    size = os.path.getsize(path)
    sent = 0
    last = ""
    for attempt in range(1, 8):
        try:
            if attempt > 1:  # ask the server how much it already has
                q = requests.put(
                    session_url,
                    headers={"Authorization": f"Bearer {token}", "Content-Length": "0",
                             "Content-Range": f"bytes */{size}"},
                    timeout=60,
                )
                if q.status_code in (200, 201):
                    return q.json()
                if q.status_code == 308:
                    rng = q.headers.get("Range")
                    sent = int(rng.split("-")[1]) + 1 if rng else 0
                elif q.status_code == 404:
                    raise YouTubeError("upload session expired")
                elif q.status_code >= 500:
                    raise requests.ConnectionError(f"status check {q.status_code}")
            with open(path, "rb") as f:
                f.seek(sent)
                data = f.read()
            headers = {"Authorization": f"Bearer {token}", "Content-Length": str(len(data)),
                       "Content-Type": "video/mp4"}
            if sent:
                headers["Content-Range"] = f"bytes {sent}-{size - 1}/{size}"
            r = requests.put(session_url, headers=headers, data=data, timeout=900)
            if r.status_code in (200, 201):
                return r.json()
            last = f"{r.status_code}: {r.text[:300]}"
            if r.status_code in (500, 502, 503, 504):
                time.sleep(3 * attempt)
                continue
            raise YouTubeError(f"upload failed: {last}")
        except (requests.ConnectionError, requests.Timeout) as e:
            last = str(e)[:200]
            log.warning("upload attempt %d interrupted (%s); resuming", attempt, last)
            time.sleep(3 * attempt)
    raise YouTubeError(f"upload failed after retries: {last}")


def upload(path: str, meta: dict, s: Settings) -> str:
    size = os.path.getsize(path)
    log.info("uploading %.1f MB to YouTube as %s ...", size / 1e6, s.privacy)
    token = access_token(s)
    session = _start_session(token, size, meta, s)
    res = _send(session, path, token)
    vid = res.get("id")
    if not vid:
        raise YouTubeError(f"upload finished but no video id returned: {str(res)[:300]}")
    log.info("uploaded: https://youtube.com/shorts/%s (status: %s)", vid, (res.get("status") or {}).get("privacyStatus"))
    return vid
