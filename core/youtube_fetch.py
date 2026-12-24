"""Build a YouTube channel catalogue + full transcripts into a local cache.

Feeds the `youtube` connector (`canopy.py setup youtube`). Needs a YouTube
Data API v3 key (set YOUTUBE_API_KEY) for the channel/video metadata;
transcripts are fetched per video via youtube-transcript-api.

Usage (CLI):  canopy.py youtube --handle @cbcnews --limit 500
Then:        canopy.py setup youtube   (ingests the cache into the index)
"""
from __future__ import annotations

import json
import os
import pathlib
import time

API_BASE = "https://www.googleapis.com/youtube/v3"


def _api_key() -> str:
    key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not key:
        raise SystemExit(
            "YOUTUBE_API_KEY not set. Get a key at https://console.cloud.google.com "
            "(enable 'YouTube Data API v3'), then: export YOUTUBE_API_KEY=..."
        )
    return key


def _get(url: str, params: dict, key: str, timeout: int = 60) -> dict:
    import urllib.parse

    params = dict(params)
    params["key"] = key
    full = url + "?" + urllib.parse.urlencode(params)
    import requests

    for attempt in range(3):
        r = requests.get(full, timeout=timeout)
        if r.status_code == 403 and "quota" in r.text.lower():
            print("  youtube: daily API quota exhausted — rerun later")
            r.raise_for_status()
        if r.status_code == 429:
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        return r.json()
    r.raise_for_status()
    return r.json()


def resolve_channel(handle_or_id: str, key: str) -> dict:
    """Resolve a channel by @handle or UC... id. Returns {id, title, uploads_playlist}."""
    params = {"part": "id,snippet,contentDetails"}
    if handle_or_id.startswith("@") or not handle_or_id.startswith("UC"):
        params["forHandle"] = handle_or_id if handle_or_id.startswith("@") else "@" + handle_or_id
    else:
        params["id"] = handle_or_id
    d = _get(f"{API_BASE}/channels", params, key)
    items = d.get("items", [])
    if not items:
        raise SystemExit(f"youtube: channel not found: {handle_or_id}")
    ch = items[0]
    return {
        "id": ch["id"],
        "title": ch.get("snippet", {}).get("title"),
        "uploads_playlist": ch.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads"),
    }


def channel_videos(playlist_id: str, key: str, limit: int) -> list[dict]:
    """Fetch the most recent `limit` videos from a channel's uploads playlist."""
    videos = []
    page_token = None
    while len(videos) < limit:
        params = {"part": "snippet,contentDetails", "playlistId": playlist_id, "maxResults": 50}
        if page_token:
            params["pageToken"] = page_token
        d = _get(f"{API_BASE}/playlistItems", params, key)
        items = d.get("items", [])
        if not items:
            break
        for it in items:
            sn = it.get("snippet", {})
            vid = sn.get("videoId")
            if not vid:
                continue
            videos.append(
                {
                    "id": vid,
                    "title": sn.get("title"),
                    "published": sn.get("publishedAt"),
                    "channel": sn.get("channelTitle"),
                }
            )
        page_token = d.get("nextPageToken")
        if not page_token:
            break
        time.sleep(0.3)
    return videos[:limit]


def video_stats(video_ids: list[str], key: str) -> dict[str, dict]:
    """views + duration for a batch of video ids (50 per call)."""
    out: dict[str, dict] = {}
    for i in range(0, len(video_ids), 50):
        part = video_ids[i : i + 50]
        d = _get(f"{API_BASE}/videos", {"part": "statistics,contentDetails", "id": ",".join(part)}, key)
        for it in d.get("items", []):
            stats = it.get("statistics", {})
            cd = (it.get("contentDetails", {}).get("duration") or "")
            dur = _parse_iso8601(cd) if cd.startswith("PT") else 0
            out[it["id"]] = {"views": int(stats.get("viewCount") or 0), "duration": dur}
        time.sleep(0.3)
    return out


def _parse_iso8601(cd: str) -> int:
    total = 0
    import re

    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", cd)
    if m:
        total = int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)
    return total


def fetch_transcript(video_id: str) -> tuple[str, str]:
    """Return (transcript_text, lang). Empty string if unavailable."""
    from youtube_transcript_api import YouTubeTranscriptApi

    try:
        tapi = YouTubeTranscriptApi()
        fetched = tapi.fetch(video_id)
        text = " ".join(seg.text for seg in fetched)
        lang = getattr(fetched, "language_code", "") or ""
        return _clean_ws(text), lang
    except Exception:
        return "", ""


def _clean_ws(s: str) -> str:
    return " ".join(s.split())


def build_catalog(handle_or_id: str, limit: int = 500, out: pathlib.Path | None = None) -> dict:
    """Full pipeline: resolve channel -> videos -> stats -> transcripts -> save JSON."""
    key = _api_key()
    ch = resolve_channel(handle_or_id, key)
    print(f"  youtube: channel {ch['title']} ({ch['id']})")
    vids = channel_videos(ch["uploads_playlist"], key, limit)
    print(f"  youtube: {len(vids)} videos in catalog")
    stats = video_stats([v["id"] for v in vids], key)
    out = out or pathlib.Path("data/sources/youtube/youtube.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    for i, v in enumerate(vids):
        s = stats.get(v["id"], {})
        v["views"] = s.get("views", 0)
        v["duration"] = s.get("duration", 0)
        if (i + 1) % 25 == 0 or i == len(vids) - 1:
            print(f"  youtube: transcript {i + 1}/{len(vids)}", flush=True)
        text, lang = fetch_transcript(v["id"])
        v["transcript"] = text
        v["transcript_lang"] = lang
        time.sleep(0.4)
    data = {"channel": ch["title"], "channel_id": ch["id"], "videos": vids}
    out.write_bytes(json.dumps(data).encode("utf-8"))
    n_tr = sum(1 for v in vids if v.get("transcript"))
    print(f"  youtube: saved {out} ({len(vids)} videos, {n_tr} with transcripts)")
    return {"channel": ch["title"], "videos": len(vids), "with_transcripts": n_tr, "out": str(out)}
