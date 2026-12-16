#!/usr/bin/env python3
"""Shared stdlib HTTP and GitHub API helpers with transient retry/backoff."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

DEFAULT_USER_AGENT = "kernel-builder"
GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")


def env_github_token(token: str = "") -> str:
    """Return an explicit GitHub token or fall back to GH_TOKEN / GITHUB_TOKEN."""
    for candidate in (token, os.environ.get("GH_TOKEN", ""), os.environ.get("GITHUB_TOKEN", "")):
        stripped = str(candidate or "").strip()
        if stripped:
            return stripped
    return ""


def github_headers(token: str = "", *, user_agent: str = DEFAULT_USER_AGENT) -> dict[str, str]:
    """Build standard GitHub REST API headers."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": user_agent or DEFAULT_USER_AGENT,
    }
    clean = str(token or "").strip()
    if clean:
        headers["Authorization"] = f"Bearer {clean}"
    return headers


def _merge_headers(
    headers: dict[str, str] | None,
    *,
    user_agent: str = DEFAULT_USER_AGENT,
) -> dict[str, str]:
    merged: dict[str, str] = {}
    if headers:
        merged.update(headers)
    if not any(k.lower() == "user-agent" for k in merged):
        merged["User-Agent"] = user_agent or DEFAULT_USER_AGENT
    return merged


def _is_retryable_error(exc: Exception) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or 500 <= exc.code < 600
    return isinstance(exc, (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError))


def _retry_delay(attempt: int, backoff: float, exc: Exception) -> float:
    if isinstance(exc, urllib.error.HTTPError) and exc.headers is not None:
        raw = exc.headers.get("Retry-After")
        if raw and raw.strip().isdigit():
            return float(min(max(1, int(raw.strip())), 30))
    return max(0.0, backoff * attempt)


def http_get_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: int = 20,
    retries: int = 3,
    backoff: float = 1.5,
    user_agent: str = DEFAULT_USER_AGENT,
) -> bytes:
    """GET a URL and return raw bytes, retrying transient network/5xx/429 errors."""
    req_headers = _merge_headers(headers, user_agent=user_agent)
    attempts = max(1, retries)
    last_err: Exception | None = None

    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(url, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:  # noqa: BLE001 - narrowed via _is_retryable_error
            if not _is_retryable_error(exc) or attempt >= attempts:
                raise
            last_err = exc
            delay = _retry_delay(attempt, backoff, exc)
            if delay > 0:
                time.sleep(delay)

    assert last_err is not None
    raise last_err


def http_get_text(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: int = 20,
    retries: int = 3,
    backoff: float = 1.5,
    user_agent: str = DEFAULT_USER_AGENT,
) -> str:
    """GET a URL and decode the response body as UTF-8."""
    return http_get_bytes(
        url,
        headers=headers,
        timeout=timeout,
        retries=retries,
        backoff=backoff,
        user_agent=user_agent,
    ).decode("utf-8", errors="replace")


def http_get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    token: str = "",
    timeout: int = 20,
    retries: int = 3,
    backoff: float = 1.5,
    user_agent: str = DEFAULT_USER_AGENT,
    getter: Callable[..., bytes | str] | None = None,
) -> Any:
    """GET a URL and parse the response as JSON."""
    req_headers = github_headers(token, user_agent=user_agent)
    if headers:
        req_headers.update(headers)
    if getter is not None:
        raw = getter(url, headers=req_headers)
    else:
        raw = http_get_bytes(
            url,
            headers=req_headers,
            timeout=timeout,
            retries=retries,
            backoff=backoff,
            user_agent=user_agent,
        )
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    return json.loads(text)


def fetch_github_releases(
    repository: str,
    *,
    token: str = "",
    per_page: int = 100,
    max_pages: int = 5,
    timeout: int = 20,
    retries: int = 3,
    user_agent: str = DEFAULT_USER_AGENT,
    getter: Callable[..., bytes | str] | None = None,
) -> list[dict[str, Any]]:
    """Fetch GitHub releases for owner/repo across up to max_pages pages."""
    if not GITHUB_REPO_RE.fullmatch(repository or ""):
        raise ValueError(f"Invalid GitHub repository: {repository!r}")
    all_releases: list[dict[str, Any]] = []
    pages = max(1, max_pages)
    for page in range(1, pages + 1):
        suffix = f"&page={page}" if page > 1 else ""
        url = f"https://api.github.com/repos/{repository}/releases?per_page={per_page}{suffix}"
        payload = http_get_json(
            url,
            token=token,
            timeout=timeout,
            retries=retries,
            user_agent=user_agent,
            getter=getter,
        )
        if not isinstance(payload, list):
            raise ValueError(f"Unexpected GitHub releases payload for {repository}")
        batch = [rel for rel in payload if isinstance(rel, dict)]
        all_releases.extend(batch)
        if len(payload) < per_page:
            break
    return all_releases


def fetch_github_release_by_tag(
    repository: str,
    tag: str,
    *,
    token: str = "",
    timeout: int = 20,
    retries: int = 3,
    user_agent: str = DEFAULT_USER_AGENT,
    getter: Callable[..., bytes | str] | None = None,
) -> dict[str, Any] | None:
    """Fetch a single published GitHub release by tag name, returning None on HTTP 404."""
    if not GITHUB_REPO_RE.fullmatch(repository or ""):
        raise ValueError(f"Invalid GitHub repository: {repository!r}")
    clean_tag = str(tag or "").strip()
    if not clean_tag:
        return None
    quoted_tag = urllib.parse.quote(clean_tag, safe="")
    url = f"https://api.github.com/repos/{repository}/releases/tags/{quoted_tag}"
    try:
        payload = http_get_json(
            url,
            token=token,
            timeout=timeout,
            retries=retries,
            user_agent=user_agent,
            getter=getter,
        )
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    return payload if isinstance(payload, dict) else None


def stream_sha256(
    url: str,
    *,
    timeout: int = 300,
    retries: int = 3,
    backoff: float = 3.0,
    user_agent: str = "kernel-builder-toolchain-bump",
) -> tuple[str, int]:
    """Download a URL in chunks with retry/backoff and return (hex_sha256, total_bytes)."""
    attempts = max(1, retries)
    last_err: Exception | None = None

    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(url, headers={"User-Agent": user_agent})
        hasher = hashlib.sha256()
        total = 0
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    hasher.update(chunk)
                    total += len(chunk)
            if total == 0:
                raise RuntimeError(f"Downloaded 0 bytes from {url}")
            return hasher.hexdigest(), total
        except Exception as exc:  # noqa: BLE001 - narrowed below
            retryable = isinstance(exc, RuntimeError) or _is_retryable_error(exc)
            if not retryable or attempt >= attempts:
                raise
            last_err = exc
            delay = _retry_delay(attempt, backoff, exc)
            print(
                f"::warning::Download attempt {attempt}/{attempts} failed for {url}: {exc}; retrying in {delay:.0f}s",
                file=sys.stderr,
            )
            if delay > 0:
                time.sleep(delay)

    assert last_err is not None
    raise last_err


def parse_telegram_targets(raw_chat_ids: str, default_topic: str = "") -> list[tuple[str, str]]:
    """Parse comma/whitespace-separated Telegram targets with optional inline `:topic_id`."""
    default_clean = str(default_topic or "").strip()
    default_clean = default_clean if default_clean.isdigit() else ""
    targets: list[tuple[str, str]] = []
    for token in re.split(r"[,\s]+", str(raw_chat_ids or "").strip()):
        if not token:
            continue
        match = re.fullmatch(r"([^:]+):([0-9]+)", token)
        if match:
            targets.append((match.group(1), match.group(2)))
        else:
            targets.append((token, default_clean))
    return targets


def _truncate_utf16(text: str, max_units: int = 4096) -> str:
    """Truncate text so its UTF-16 code-unit length stays within Telegram's limit."""
    raw = str(text or "")
    if len(raw.encode("utf-16-le")) // 2 <= max_units:
        return raw
    out: list[str] = []
    used = 0
    for ch in raw:
        w = len(ch.encode("utf-16-le")) // 2
        if used + w > max_units:
            break
        out.append(ch)
        used += w
    return "".join(out)


_HTML_TAG_RE = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9]*)\b[^>]*>")


def _truncate_html_utf16(text: str, max_units: int = 4096) -> str:
    """Truncate Telegram HTML safely by UTF-16 units without breaking tags or entities."""
    raw = str(text or "")
    if len(raw.encode("utf-16-le")) // 2 <= max_units:
        return raw
    # Reserve headroom for closing any open tags (e.g. </code></pre></b>).
    reserve = min(64, max(0, max_units // 8))
    cut = _truncate_utf16(raw, max(1, max_units - reserve))
    # Drop any incomplete trailing HTML tag or entity.
    last_lt = cut.rfind("<")
    last_gt = cut.rfind(">")
    if last_lt > last_gt:
        cut = cut[:last_lt]
    cut = re.sub(r"&[A-Za-z0-9#]{0,10}$", "", cut).rstrip()
    # Close any unclosed formatting tags in reverse order.
    open_tags: list[str] = []
    for m in _HTML_TAG_RE.finditer(cut):
        is_close, tag = bool(m.group(1)), m.group(2).lower()
        if not is_close:
            open_tags.append(tag)
        else:
            for idx in range(len(open_tags) - 1, -1, -1):
                if open_tags[idx] == tag:
                    del open_tags[idx:]
                    break
    closing = "".join(f"</{tag}>" for tag in reversed(open_tags))
    if closing and (len((cut + closing).encode("utf-16-le")) // 2) > max_units:
        closing_units = len(closing.encode("utf-16-le")) // 2
        cut = _truncate_utf16(cut, max(0, max_units - closing_units))
        last_lt = cut.rfind("<")
        last_gt = cut.rfind(">")
        if last_lt > last_gt:
            cut = cut[:last_lt]
        cut = re.sub(r"&[A-Za-z0-9#]{0,10}$", "", cut).rstrip()
    return cut + closing


def send_telegram_text(
    bot_token: str,
    raw_chat_ids: str,
    text: str,
    *,
    parse_mode: str = "",
    default_topic: str = "",
    timeout: int = 20,
    retries: int = 2,
    backoff: float = 1.5,
    label: str = "Telegram notification",
    verbose: bool = False,
    reply_markup: dict[str, Any] | None = None,
) -> int:
    """Send a plain-text Telegram message to one or more chat[:topic] targets with retry."""
    clean_token = str(bot_token or "").strip()
    admin_chat_ids = str(os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "")).strip()
    if admin_chat_ids:
        # Route CI/ops alerts to TELEGRAM_ADMIN_CHAT_ID without leaking the public channel's default_topic.
        targets = parse_telegram_targets(admin_chat_ids, "")
    else:
        targets = parse_telegram_targets(raw_chat_ids, default_topic)
    clean_mode = str(parse_mode or "").strip()
    raw_stripped = str(text or "").strip()
    truncated = _truncate_html_utf16(raw_stripped, 4096) if clean_mode.upper() == "HTML" else _truncate_utf16(raw_stripped, 4096)
    if not clean_token or not targets or not truncated:
        if verbose:
            print("Telegram notification skipped: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is not set")
        return 0

    sent = 0
    url = f"https://api.telegram.org/bot{clean_token}/sendMessage"
    attempts = max(1, retries)

    for idx, (chat_id, topic_id) in enumerate(targets, start=1):
        payload: dict[str, str] = {
            "chat_id": chat_id,
            "text": truncated,
            "disable_web_page_preview": "true",
        }
        if clean_mode:
            payload["parse_mode"] = clean_mode
        if topic_id:
            payload["message_thread_id"] = topic_id
        if reply_markup:
            payload["reply_markup"] = json.dumps(reply_markup, separators=(",", ":"))
        body = urllib.parse.urlencode(payload).encode("utf-8")

        delivered = False
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            req = urllib.request.Request(url, data=body, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    status = getattr(resp, "status", 200)
                    if 200 <= status < 300:
                        delivered = True
                        break
                    last_exc = RuntimeError(f"HTTP {status}")
                    if attempt >= attempts:
                        break
                    if backoff > 0:
                        time.sleep(backoff * attempt)
            except Exception as exc:  # noqa: BLE001 - narrowed below
                last_exc = exc
                if not _is_retryable_error(exc) or attempt >= attempts:
                    break
                delay = _retry_delay(attempt, backoff, exc)
                if delay > 0:
                    time.sleep(delay)

        if delivered:
            sent += 1
            if verbose:
                print(f"Telegram alert sent to target {idx}")
        elif last_exc is not None:
            print(f"::warning::{label} failed for target {idx}: {last_exc}", file=sys.stderr)

    return sent
