from __future__ import annotations

import datetime as dt
import html
import json
import re
import urllib.parse
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

try:
    import gh_http
except ImportError:  # package import (scripts.news.*)
    from .. import gh_http

EMOJI_RE = re.compile(
    r"[\U0001F000-\U0001FAFF\u2139\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0E\uFE0F]"
)


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as ISO-8601 Z string."""
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utf16_len(text: str) -> int:
    """Return length of ``text`` in Telegram UTF-16 code units."""
    return len(str(text or "").encode("utf-16-le")) // 2


STATE_RELEASE_TAG = "telegram-news-state"


STATE_RELEASE_NAME = "Telegram News Feed State (Internal)"


STATE_SCHEMA_VERSION = 1


STATE_MARKER_RE = re.compile(r"<!--\s*telegram-news-state:(\{.*?\})\s*-->", re.S)


MAX_SEEN_IDS = 30


DEFAULT_USER_AGENT = "kernel-builder-news-feed"


RSS_USER_AGENT = "Mozilla/5.0 (compatible; kernel-builder-news-feed/1.0)"


VALID_FEED_TYPES = frozenset(
    {"github_release", "rss", "github_actions", "gitlab_commits", "github_commits", "asb"}
)


ADMIN_BUILD_ACTION_BUTTONS: dict[str, tuple[str, str]] = {
    "build-aospa": ("Build AOSPA", "preset:ask:aospa-daily"),
    "build-aospa-lkm": ("Build AOSPA LKM", "lkm:go:calcite:latest"),
    "build-evox": ("Build EvoX", "preset:ask:evox-daily"),
    "preflight-aospa": ("Pre-Flight AOSPA", "cl:pf:aospa-shadedark"),
    "preflight-evox": ("Pre-Flight EvoX", "cl:pf:evolutionx"),
    "preflight-pixelos": ("Pre-Flight PixelOS", "cl:pf:pixelos"),
    "check-updates": ("Check SUSFS Pins", "ops:ask:check-updates"),
}


VALID_TAG_RE = re.compile(r"^[A-Za-z0-9._-]+$")


IMAGE_EXT_RE = re.compile(r"\.(?:jpe?g|png|webp|gif)(?:[?#].*)?$", re.I)


MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


@dataclass
class NewsPost:
    """Single formatted Telegram news item ready for publishing or preview."""

    feed_id: str
    item_id: str
    title: str
    text: str
    item_url: str = ""
    photo_url: str = ""
    link_preview_options: dict[str, Any] = field(default_factory=lambda: {"is_disabled": True})
    silent: bool = False
    directory_item: dict[str, str] | None = None
    meta: dict[str, str] = field(default_factory=dict)


def strip_emojis(text: str) -> str:
    """Remove emojis while preserving line breaks and trimming redundant spaces."""
    cleaned_lines: list[str] = []
    for line in str(text or "").splitlines():
        no_emoji = EMOJI_RE.sub("", line)
        cleaned_lines.append(re.sub(r"[ \t]{2,}", " ", no_emoji).strip())
    return "\n".join(cleaned_lines).strip()


_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


def safe_url(url: Any) -> str:
    """Return a validated public HTTP(S) URL without control chars, userinfo, or local hosts."""
    raw = str(url or "")
    if _CONTROL_CHAR_RE.search(raw):
        return ""
    clean = raw.strip(" ")
    if not clean or not re.fullmatch(r"https?://[^\s<>\"']+", clean, re.I):
        return ""
    try:
        parsed = urllib.parse.urlsplit(clean)
        _ = parsed.port
    except ValueError:
        return ""
    if parsed.scheme.lower() not in {"http", "https"}:
        return ""
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return ""
    hostname = parsed.hostname or ""
    if not hostname or gh_http.is_private_or_local_host(hostname):
        return ""
    return clean


def _self_repo_url_patterns(self_repo: str) -> list[re.Pattern[str]]:
    clean = str(self_repo or "").strip().strip("/")
    if not clean or "/" not in clean:
        return []
    owner, repo = clean.split("/", 1)
    return [
        re.compile(
            rf"https?://[^\s<>\"']*?(?:github\.com|githubusercontent\.com)/{re.escape(owner)}/{re.escape(repo)}(?:[/?#][^\s<>\"']*)?",
            re.I,
        ),
        re.compile(
            rf"https?://{re.escape(owner)}\.github\.io/{re.escape(repo)}(?:[/?#][^\s<>\"']*)?",
            re.I,
        ),
    ]


def sanitize_public_text(text: str, self_repo: str = "") -> str:  # noqa: ARG001
    """Strip emojis from public Telegram posts (GitHub/Hub URLs permitted)."""
    cleaned = strip_emojis(text)
    lines = [re.sub(r"[ \t]{2,}", " ", ln).rstrip() for ln in cleaned.splitlines()]
    return "\n".join(lines).strip()


def sanitize_public_url(url: Any, self_repo: str = "") -> str:  # noqa: ARG001
    """Validate HTTP(S) URL safety for public Telegram posts."""
    return safe_url(url)


def esc_text(text: Any) -> str:
    return html.escape(str(text or ""), quote=False)


def esc_attr(url: Any) -> str:
    return html.escape(str(url or ""), quote=True)


def human_size(num_bytes: Any) -> str:
    """Format byte counts concisely like Pzqqt's channel (e.g. 14.2 MB)."""
    try:
        size = int(num_bytes)
    except (TypeError, ValueError):
        return ""
    if size < 0:
        return ""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024.0:.1f} KB"
    if size < 1024 * 1024 * 1024:
        return f"{size / (1024.0 * 1024.0):.1f} MB"
    return f"{size / (1024.0 * 1024.0 * 1024.0):.1f} GB"


def format_duration(seconds: int) -> str:
    """Format duration as Xm Ys or Xh Ym Zs."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m {secs}s"
    if minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def parse_datetime_any(raw: Any) -> dt.datetime | None:
    """Parse ISO-8601 or RFC-2822 timestamps into UTC datetimes."""
    text = str(raw or "").strip()
    if not text:
        return None
    norm = f"{text[:-1]}+00:00" if text.endswith("Z") else text
    try:
        parsed = dt.datetime.fromisoformat(norm)
        return parsed.replace(tzinfo=dt.timezone.utc) if parsed.tzinfo is None else parsed.astimezone(dt.timezone.utc)
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(text)
        return parsed.replace(tzinfo=dt.timezone.utc) if parsed.tzinfo is None else parsed.astimezone(dt.timezone.utc)
    except (TypeError, ValueError):
        return None


def format_iso_date(raw: Any) -> str:
    parsed = parse_datetime_any(raw)
    if parsed is None:
        return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    return parsed.strftime("%Y-%m-%d")


def format_long_date(raw: Any) -> str:
    parsed = parse_datetime_any(raw)
    if parsed is None:
        parsed = dt.datetime.now(dt.timezone.utc)
    return f"{parsed.day} {MONTH_NAMES[parsed.month - 1]} {parsed.year}"


def truncate_plain(text: str, max_chars: int) -> str:
    """Collapse internal whitespace and truncate cleanly at a word boundary."""
    compact = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(compact) <= max_chars:
        return compact
    if max_chars <= 3:
        return compact[: max(0, max_chars)]
    slice_end = compact.rfind(" ", 0, max_chars - 3)
    cut = slice_end if slice_end >= max_chars // 2 else max_chars - 3
    return compact[:cut].rstrip(" ,;:-.") + "..."


def resolve_telegram_targets(
    news_chat_id: str = "",
    news_topic_id: str = "",
    fallback_chat_id: str = "",
    fallback_topic_id: str = "",
) -> list[tuple[str, str]]:
    """Resolve destination Telegram (chat_id, topic_id) pairs.

    When TELEGRAM_NEWS_CHAT_ID is set, targets ONLY inherit TELEGRAM_NEWS_TOPIC_ID
    (never leaking the build channel's TELEGRAM_TOPIC_ID). Falls back to
    TELEGRAM_CHAT_ID + TELEGRAM_TOPIC_ID only when TELEGRAM_NEWS_CHAT_ID is empty.
    """
    raw_news = str(news_chat_id or "").strip()
    if raw_news:
        parsed = gh_http.parse_telegram_targets(raw_news, str(news_topic_id or "").strip())
    else:
        parsed = gh_http.parse_telegram_targets(str(fallback_chat_id or "").strip(), str(fallback_topic_id or "").strip())

    deduped: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for pair in parsed:
        if pair not in seen:
            seen.add(pair)
            deduped.append(pair)
    return deduped


def apply_feed_topic(targets: list[tuple[str, str]], feed_topic_id: str = "") -> list[tuple[str, str]]:
    """Override target topic_id for feeds that specify an explicit numeric topic_id."""
    clean_topic = str(feed_topic_id or "").strip()
    if not clean_topic.isdigit():
        return list(targets)
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for chat_id, _ in targets:
        pair = (chat_id, clean_topic)
        if pair not in seen:
            seen.add(pair)
            out.append(pair)
    return out


def target_storage_key(chat_id: str, topic_id: str = "") -> str:
    clean_topic = str(topic_id or "").strip()
    return f"{chat_id}:{clean_topic}" if clean_topic else str(chat_id)


def is_quiet_hours(quiet_cfg: Any, *, now_utc: dt.datetime | None = None) -> bool:
    """Return True when current local time falls inside configured quiet hours."""
    if not isinstance(quiet_cfg, dict) or not bool(quiet_cfg.get("enabled", False)):
        return False
    try:
        tz_offset = int(quiet_cfg.get("tz_offset_hours", 7))
        start_h = int(quiet_cfg.get("start_hour", 23))
        end_h = int(quiet_cfg.get("end_hour", 7))
    except (TypeError, ValueError):
        return False
    if start_h == end_h:
        return False
    now = now_utc or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    local_hour = (now.astimezone(dt.timezone.utc) + dt.timedelta(hours=tz_offset)).hour
    if start_h > end_h:
        return local_hour >= start_h or local_hour < end_h
    return start_h <= local_hour < end_h


def load_feeds_config(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load and lightly validate config/news-feeds.json."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("news-feeds config must be a JSON object")
    defaults = doc.get("defaults") if isinstance(doc.get("defaults"), dict) else {}
    raw_feeds = doc.get("feeds")
    if not isinstance(raw_feeds, list):
        raise ValueError("news-feeds config must define a 'feeds' list")
    return defaults, [f for f in raw_feeds if isinstance(f, dict)]


def _format_hashtags(raw_tags: Any, self_repo: str = "") -> str:
    if not isinstance(raw_tags, list):
        return ""
    cleaned: list[str] = []
    for tag in raw_tags:
        s = sanitize_public_text(str(tag or "").strip(), self_repo)
        if s.startswith("#") and len(s) > 1:
            cleaned.append(s)
    return " ".join(cleaned)


def _format_release_tag_display(tag_name: str, feed: dict[str, Any]) -> str:
    strip_prefix = str(feed.get("tag_display_strip_prefix") or "")
    add_prefix = str(feed.get("tag_display_prefix") or "")
    display = tag_name
    if strip_prefix and display.startswith(strip_prefix):
        display = display[len(strip_prefix) :]
    if add_prefix and not display.startswith(add_prefix):
        display = f"{add_prefix}{display}"
    return display


def _xml_local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if tag else ""


def _strip_html(raw_html: str) -> str:
    raw = str(raw_html or "")
    no_scripts = re.sub(r"(?is)<(?:script|style)[^>]*>.*?</(?:script|style)>", " ", raw)
    no_tags = re.sub(r"<[^>]+>", " ", no_scripts)
    return re.sub(r"\s+", " ", html.unescape(no_tags)).strip()


def _extract_img_from_html(raw_html: str) -> str:
    unescaped = html.unescape(str(raw_html or ""))
    for m in re.finditer(r"""<img\b[^>]*?\s+src=["']([^"']+)["']""", unescaped, re.I):
        url = safe_url(m.group(1))
        if url and IMAGE_EXT_RE.search(url):
            return url
    return ""
