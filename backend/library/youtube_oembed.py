import logging
import re
from urllib.parse import parse_qs, urlsplit

import requests

logger = logging.getLogger(__name__)

OEMBED_URL = "https://www.youtube.com/oembed"
OEMBED_TIMEOUT_SECONDS = 10
VIDEO_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{11}")


def get_video_id(video_url: str) -> str | None:
    """Recognize single-video links, including livestreams and Shorts."""
    try:
        parsed = urlsplit(video_url.strip())
    except ValueError:
        return None
    if parsed.scheme not in {"https", "http"}:
        return None
    parts = parsed.path.strip("/").split("/")
    if parsed.netloc == "youtu.be" and len(parts) == 1:
        video_id = parts[0]
    elif parsed.netloc in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        if parts == ["watch"]:
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        elif len(parts) == 2 and parts[0] in {"live", "shorts", "embed"}:
            video_id = parts[1]
        else:
            return None
    else:
        return None
    return video_id if VIDEO_ID_PATTERN.fullmatch(video_id) else None


def fetch_video_metadata(video_url: str) -> dict[str, str]:
    """Fetch the title and publishing channel from public YouTube oEmbed."""
    try:
        response = requests.get(
            OEMBED_URL, params={"url": video_url, "format": "json"}, timeout=OEMBED_TIMEOUT_SECONDS
        )
        if response.status_code != 200:
            logger.info("YouTube oEmbed answered %s for %s", response.status_code, video_url)
            return {}
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        logger.info("YouTube oEmbed failed for %s: %s", video_url, exc)
        return {}
    if not isinstance(payload, dict):
        return {}
    return {
        field: value.strip()
        for field, key in (("title", "title"), ("byline", "author_name"))
        if isinstance(value := payload.get(key), str) and value.strip()
    }


def fetch_channel_name(video_url: str) -> str | None:
    """Look up the channel even when yt-dlp metadata is unavailable."""
    return fetch_video_metadata(video_url).get("byline")
