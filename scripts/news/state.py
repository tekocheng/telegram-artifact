from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable

try:
    import gh_http
except ImportError:  # package import (scripts.news.*)
    from .. import gh_http

from .common import (
    DEFAULT_USER_AGENT,
    MAX_SEEN_IDS,
    NewsPost,
    STATE_MARKER_RE,
    STATE_RELEASE_NAME,
    STATE_RELEASE_TAG,
    STATE_SCHEMA_VERSION,
    utc_now_iso,
)

MAX_STATE_ID_LEN = 256
MAX_STATE_TITLE_LEN = 256
MAX_STATE_ERROR_LEN = 240
MAX_STATE_BODY_CHARS = 125_000


def make_empty_state() -> dict[str, Any]:
    return {
        "v": STATE_SCHEMA_VERSION,
        "updated_at": "",
        "feeds": {},
        "muted_feeds": [],
        "directory_items": {},
        "directory_messages": {},
    }


def normalize_state(raw: Any, *, active_feed_ids: Iterable[str] | None = None) -> dict[str, Any]:
    """Normalize loaded state JSON into a predictable schema with bounded string sizes."""
    base = make_empty_state()
    if not isinstance(raw, dict):
        return base
    base["updated_at"] = str(raw.get("updated_at") or "")[:64]

    active_set: set[str] | None = None
    active_lower: set[str] | None = None
    if active_feed_ids is not None:
        active_set = {str(x or "").strip() for x in active_feed_ids if str(x or "").strip()}
        active_lower = {x.lower() for x in active_set}

    raw_feeds = raw.get("feeds")
    if isinstance(raw_feeds, dict):
        cleaned_feeds: dict[str, Any] = {}
        for fid, entry in raw_feeds.items():
            clean_fid = str(fid or "").strip()
            if not clean_fid or not isinstance(entry, dict):
                continue
            if active_set is not None and clean_fid not in active_set:
                continue
            raw_seen = entry.get("seen_ids")
            seen_list: list[str] = []
            seen_set: set[str] = set()
            if isinstance(raw_seen, list):
                for item in raw_seen:
                    s = str(item or "").strip()[:MAX_STATE_ID_LEN]
                    if s and s not in seen_set:
                        seen_set.add(s)
                        seen_list.append(s)
            cleaned_feeds[clean_fid] = {
                "seen_ids": seen_list[:MAX_SEEN_IDS],
                "last_id": str(entry.get("last_id") or "").strip()[:MAX_STATE_ID_LEN],
                "last_title": str(entry.get("last_title") or "")[:MAX_STATE_TITLE_LEN],
                "last_posted_at": str(entry.get("last_posted_at") or "")[:64],
                "last_checked_at": str(entry.get("last_checked_at") or "")[:64],
                "last_error": str(entry.get("last_error") or "")[:MAX_STATE_ERROR_LEN],
                "consecutive_errors": (
                    int(entry["consecutive_errors"])
                    if isinstance(entry.get("consecutive_errors"), int)
                    and not isinstance(entry.get("consecutive_errors"), bool)
                    and int(entry["consecutive_errors"]) >= 0
                    else 0
                ),
                "error_alerted": bool(entry.get("error_alerted", False)),
                "seeded": bool(entry.get("seeded", True)),
            }
        base["feeds"] = cleaned_feeds

    raw_muted = raw.get("muted_feeds")
    if isinstance(raw_muted, list):
        muted_set = {str(x or "").strip().lower() for x in raw_muted if str(x or "").strip()}
        if active_lower is not None:
            muted_set &= active_lower
        base["muted_feeds"] = sorted(muted_set)

    raw_dir_items = raw.get("directory_items")
    if isinstance(raw_dir_items, dict):
        cleaned_dir: dict[str, dict[str, str]] = {}
        for fid, entry in raw_dir_items.items():
            clean_fid = str(fid or "").strip()
            if not clean_fid or not isinstance(entry, dict):
                continue
            if active_set is not None and clean_fid not in active_set:
                continue
            cleaned_dir[clean_fid] = {
                "title": str(entry.get("title") or clean_fid)[:MAX_STATE_TITLE_LEN],
                "version": str(entry.get("version") or "")[:MAX_STATE_TITLE_LEN],
                "release_url": str(entry.get("release_url") or "")[:1024],
                "download_label": str(entry.get("download_label") or "")[:MAX_STATE_TITLE_LEN],
                "download_url": str(entry.get("download_url") or "")[:1024],
                "date": str(entry.get("date") or "")[:64],
            }
        base["directory_items"] = cleaned_dir

    raw_dir_msgs = raw.get("directory_messages")
    if isinstance(raw_dir_msgs, dict):
        cleaned_msgs: dict[str, dict[str, Any]] = {}
        for key, entry in raw_dir_msgs.items():
            clean_key = str(key or "").strip()
            if not clean_key or not isinstance(entry, dict):
                continue
            mid = entry.get("message_id")
            if isinstance(mid, int) and not isinstance(mid, bool) and mid > 0:
                cleaned_msgs[clean_key] = {
                    "message_id": mid,
                    "hash": str(entry.get("hash") or "")[:64],
                    "updated_at": str(entry.get("updated_at") or "")[:64],
                }
        base["directory_messages"] = cleaned_msgs

    return base


def parse_state_body(body: str) -> dict[str, Any]:
    """Extract normalized news state JSON from a hidden GitHub Release body."""
    raw = str(body or "").strip()
    if not raw:
        return make_empty_state()
    match = STATE_MARKER_RE.search(raw)
    candidate = match.group(1) if match else raw
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as exc:
        print(f"::warning::Corrupt non-empty telegram-news-state body: {exc}", file=sys.stderr)
        raise ValueError(f"Corrupt telegram-news-state body: {exc}") from exc
    if not isinstance(parsed, dict):
        print("::warning::Corrupt non-empty telegram-news-state body: root is not a JSON object", file=sys.stderr)
        raise ValueError("Corrupt telegram-news-state body: expected JSON object")
    return normalize_state(parsed)


def render_state_body(state: dict[str, Any], *, active_feed_ids: Iterable[str] | None = None) -> str:
    """Serialize state JSON safely inside a hidden HTML comment."""
    norm = normalize_state(state, active_feed_ids=active_feed_ids)
    payload = json.dumps(norm, separators=(",", ":"), sort_keys=True)
    # Prevent '--' from prematurely terminating an HTML comment.
    payload = payload.replace("--", "\\u002d\\u002d")
    body = (
        "Internal state store for kernel-builder automated Telegram News Feed.\n"
        "Do not edit manually; managed by scripts/news_feed.py.\n\n"
        f"<!-- telegram-news-state:{payload} -->\n"
    )
    if len(body) > MAX_STATE_BODY_CHARS:
        raise ValueError(
            f"Serialized telegram-news-state body ({len(body)} chars) exceeds GitHub's {MAX_STATE_BODY_CHARS}-char limit"
        )
    return body


class StateStore:
    def load(self) -> dict[str, Any]:
        raise NotImplementedError

    def save(self, state: dict[str, Any]) -> None:
        raise NotImplementedError


class FileStateStore(StateStore):
    """Local JSON file state store for tests and offline dry runs."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return make_empty_state()
        raw = self.path.read_text(encoding="utf-8")
        if not raw.strip():
            return make_empty_state()
        if STATE_MARKER_RE.search(raw):
            return parse_state_body(raw)
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            print(f"::warning::Corrupt local news state file {self.path}: {exc}", file=sys.stderr)
            raise ValueError(f"Corrupt local news state file {self.path}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"Corrupt local news state file {self.path}: expected JSON object")
        return normalize_state(parsed)

    def save(self, state: dict[str, Any]) -> None:
        norm = normalize_state(state)
        norm["updated_at"] = utc_now_iso()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(norm, indent=2, sort_keys=True) + "\n", encoding="utf-8")


class GitHubReleaseStateStore(StateStore):
    """Persists news feed state in a hidden draft GitHub Release (telegram-news-state)."""

    def __init__(self, repo: str, token: str, *, api_base: str = "https://api.github.com") -> None:
        self.repo = repo.strip()
        self.token = token.strip()
        self.api_base = api_base.rstrip("/")
        self._draft_release_id: int | None = None

    def _gh_request(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: dict[str, Any] | None = None,
        retries: int = 3,
        backoff: float = 1.5,
    ) -> Any:
        url = f"{self.api_base}{path}"
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": DEFAULT_USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        attempts = max(1, int(retries))
        last_err: Exception | None = None
        for attempt in range(1, attempts + 1):
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=25) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                    return json.loads(raw) if raw.strip() else {}
            except Exception as exc:  # noqa: BLE001 - narrowed via gh_http._is_retryable_error
                if not gh_http._is_retryable_error(exc) or attempt >= attempts:
                    raise
                last_err = exc
                delay = gh_http._retry_delay(attempt, backoff, exc)
                if delay > 0:
                    time.sleep(delay)
        assert last_err is not None
        raise last_err

    def _find_state_release(self) -> dict[str, Any] | None:
        for page in range(1, 6):
            items = self._gh_request(f"/repos/{self.repo}/releases?per_page=100&page={page}")
            if not isinstance(items, list) or not items:
                break
            for rel in items:
                if isinstance(rel, dict) and str(rel.get("tag_name") or "").strip().lower() == STATE_RELEASE_TAG:
                    if isinstance(rel.get("id"), int):
                        self._draft_release_id = rel["id"]
                    return rel
            if len(items) < 100:
                break
        return None

    def load(self) -> dict[str, Any]:
        rel = self._find_state_release()
        if not rel:
            return make_empty_state()
        return parse_state_body(str(rel.get("body") or ""))

    def save(self, state: dict[str, Any]) -> None:
        norm = normalize_state(state)
        norm["updated_at"] = utc_now_iso()
        body = render_state_body(norm)
        if self._draft_release_id is None:
            existing = self._find_state_release()
            if existing and isinstance(existing.get("id"), int):
                self._draft_release_id = existing["id"]

        payload = {
            "tag_name": STATE_RELEASE_TAG,
            "name": STATE_RELEASE_NAME,
            "body": body,
            "draft": True,
            "prerelease": False,
        }
        if self._draft_release_id is not None:
            self._gh_request(
                f"/repos/{self.repo}/releases/{self._draft_release_id}",
                method="PATCH",
                payload=payload,
            )
            return

        created = self._gh_request(
            f"/repos/{self.repo}/releases",
            method="POST",
            payload=payload,
        )
        if isinstance(created, dict) and isinstance(created.get("id"), int):
            self._draft_release_id = created["id"]


def _merge_seen_ids(existing: list[str], additions: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    # Keep newest additions at front, preserve older history up to MAX_SEEN_IDS.
    for item_id in [*additions, *existing]:
        s = str(item_id or "").strip()[:MAX_STATE_ID_LEN]
        if s and s not in seen:
            seen.add(s)
            merged.append(s)
    return merged[:MAX_SEEN_IDS]


def _update_directory_item_from_fetched(state: dict[str, Any], feed: dict[str, Any], fetched: list[NewsPost]) -> bool:
    if not bool(feed.get("directory", False)) or not fetched:
        return False
    dir_item = fetched[0].directory_item
    if not isinstance(dir_item, dict):
        return False
    fid = str(feed["id"])
    dir_items = state.setdefault("directory_items", {})
    if dir_items.get(fid) == dir_item:
        return False
    dir_items[fid] = dir_item
    return True


def _select_unseen_posts(
    ftype: str,
    fetched: list[NewsPost],
    seen_set: set[str],
    *,
    format_style: str = "",
) -> list[NewsPost]:
    """Select newly arrived unseen items without backfilling older items below an already-seen item."""
    if ftype == "rss" and str(format_style or "").strip().lower() == "kernel_org":
        return [p for p in fetched if p.item_id not in seen_set]
    if ftype in {"github_release", "github_actions", "gitlab_commits", "github_commits", "asb", "rss"}:
        newer: list[NewsPost] = []
        for post in fetched:
            if post.item_id in seen_set:
                break
            newer.append(post)
        return newer
    return [p for p in fetched if p.item_id not in seen_set]
