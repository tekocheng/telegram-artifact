#!/usr/bin/env python3
"""Shared stdlib HTTP and GitHub API helpers with transient retry/backoff."""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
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
DEFAULT_MAX_BYTES = 10 * 1024 * 1024  # 10 MiB safety cap
GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
_ORIG_URLOPEN = urllib.request.urlopen
_SENSITIVE_REDIRECT_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie"})
_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
    }
)
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")


def _ip_is_disallowed(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _ip_is_disallowed(ip.ipv4_mapped)
    return False


def is_private_or_local_host(host: str) -> bool:
    """Return True if host is empty, local, link-local, private, or an obfuscated IP literal."""
    clean = str(host or "").strip().lower().rstrip(".")
    if not clean:
        return True
    if clean in _BLOCKED_HOSTNAMES or any(clean.endswith(sfx) for sfx in _BLOCKED_HOST_SUFFIXES):
        return True
    # Strip IPv6 brackets and zone identifiers (e.g. fe80::1%eth0) before IP parsing.
    ip_cand = clean.strip("[]").split("%", 1)[0]
    try:
        return _ip_is_disallowed(ipaddress.ip_address(ip_cand))
    except ValueError:
        pass
    # Reject single-integer or hex IPv4 literals (e.g. 2130706433, 0x7f000001).
    if re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)", ip_cand):
        try:
            num = int(ip_cand, 0)
            if 0 <= num <= 0xFFFFFFFF:
                return _ip_is_disallowed(ipaddress.IPv4Address(num))
        except ValueError:
            return True
    # Reject octal/hex/short dotted IPv4 forms (e.g. 0177.0.0.1, 127.1).
    parts = ip_cand.split(".")
    if 2 <= len(parts) <= 4 and all(re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)", p) for p in parts):
        try:
            octets: list[int] = []
            for p in parts[:-1]:
                val = int(p, 16) if p.startswith("0x") else (int(p, 8) if p.startswith("0") and len(p) > 1 else int(p, 10))
                if not 0 <= val <= 255:
                    return True
                octets.append(val)
            last = parts[-1]
            last_val = int(last, 16) if last.startswith("0x") else (int(last, 8) if last.startswith("0") and len(last) > 1 else int(last, 10))
            remaining_bits = (5 - len(parts)) * 8
            if not 0 <= last_val < (1 << remaining_bits):
                return True
            packed = 0
            for idx, val in enumerate(octets):
                packed |= val << (24 - idx * 8)
            packed |= last_val
            return _ip_is_disallowed(ipaddress.IPv4Address(packed))
        except ValueError:
            return True
    return False


def _origin_key(parts: urllib.parse.SplitResult) -> tuple[str, str, int]:
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    default_port = 443 if scheme == "https" else 80
    return (scheme, host, parts.port or default_port)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler blocking SSRF targets and stripping credentials cross-origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        target = urllib.parse.urljoin(req.full_url, newurl)
        dest = urllib.parse.urlsplit(target)
        if dest.scheme.lower() not in {"http", "https"}:
            raise urllib.error.URLError(f"Blocked redirect to disallowed scheme: {dest.scheme!r}")
        if dest.username is not None or dest.password is not None or "@" in dest.netloc:
            raise urllib.error.URLError("Blocked redirect containing URL userinfo")
        if is_private_or_local_host(dest.hostname or ""):
            raise urllib.error.URLError(f"Blocked redirect to private/local host: {dest.hostname!r}")

        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None

        orig = urllib.parse.urlsplit(req.full_url)
        try:
            same_origin = _origin_key(orig) == _origin_key(dest)
        except ValueError:
            same_origin = False

        if not same_origin:
            for hdr_map in (new_req.headers, new_req.unredirected_hdrs):
                for key in list(hdr_map.keys()):
                    if key.lower() in _SENSITIVE_REDIRECT_HEADERS:
                        del hdr_map[key]
        return new_req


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


def _extract_telegram_retry_after(exc: urllib.error.HTTPError) -> int | None:
    """Extract Telegram JSON parameters.retry_after from an HTTPError body once."""
    body = getattr(exc, "_cached_body", None)
    if body is None and getattr(exc, "fp", None) is not None:
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            body = ""
        try:
            setattr(exc, "_cached_body", body)
        except Exception:  # noqa: BLE001
            pass
    if body:
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                params = parsed.get("parameters")
                if isinstance(params, dict):
                    ra = params.get("retry_after")
                    if isinstance(ra, (int, float)) and not isinstance(ra, bool) and ra > 0:
                        return int(ra)
        except Exception:  # noqa: BLE001
            pass
    return None


def _retry_delay(attempt: int, backoff: float, exc: Exception, *, max_delay: float = 30.0) -> float:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.headers is not None:
            raw = exc.headers.get("Retry-After")
            if raw and raw.strip().isdigit():
                return float(min(max(1, int(raw.strip())), max_delay))
        if exc.code == 429:
            ra = _extract_telegram_retry_after(exc)
            if ra is not None:
                return float(min(max(1, ra), max_delay))
    return max(0.0, backoff * attempt)


def _read_capped(resp: Any, max_bytes: int, url: str) -> bytes:
    limit = max(1, int(max_bytes))
    try:
        data = resp.read(limit + 1)
    except TypeError:
        data = resp.read()
    if len(data) > limit:
        raise ValueError(f"Response from {url} exceeded {limit} bytes")
    return data


def http_get_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: int = 20,
    retries: int = 3,
    backoff: float = 1.5,
    user_agent: str = DEFAULT_USER_AGENT,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> bytes:
    """GET a URL and return raw bytes, retrying transient network/5xx/429 errors."""
    req_headers = _merge_headers(headers, user_agent=user_agent)
    attempts = max(1, retries)
    last_err: Exception | None = None
    use_safe_opener = urllib.request.urlopen is _ORIG_URLOPEN
    opener = urllib.request.build_opener(_SafeRedirectHandler()) if use_safe_opener else None

    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(url, headers=req_headers)
        try:
            ctx = opener.open(req, timeout=timeout) if opener is not None else urllib.request.urlopen(req, timeout=timeout)
            with ctx as resp:
                return _read_capped(resp, max_bytes, url)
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
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> str:
    """GET a URL and decode the response body as UTF-8."""
    return http_get_bytes(
        url,
        headers=headers,
        timeout=timeout,
        retries=retries,
        backoff=backoff,
        user_agent=user_agent,
        max_bytes=max_bytes,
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
    max_bytes: int = DEFAULT_MAX_BYTES,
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
            max_bytes=max_bytes,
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
_TRAILING_ENTITY_RE = re.compile(r"&(?:[A-Za-z][A-Za-z0-9]{0,15}|#[0-9]{1,7}|#x[0-9A-Fa-f]{1,6})?$")


def _utf16_len(text: str) -> int:
    return len(str(text or "").encode("utf-16-le")) // 2


def _clean_html_cut(fragment: str) -> str:
    cut = fragment
    last_lt = cut.rfind("<")
    last_gt = cut.rfind(">")
    if last_lt > last_gt:
        cut = cut[:last_lt]
    return _TRAILING_ENTITY_RE.sub("", cut).rstrip()


def _closing_tags_for(fragment: str) -> str:
    open_tags: list[str] = []
    for m in _HTML_TAG_RE.finditer(fragment):
        if m.group(0).endswith("/>"):
            continue
        is_close, tag = bool(m.group(1)), m.group(2).lower()
        if not is_close:
            open_tags.append(tag)
        else:
            for idx in range(len(open_tags) - 1, -1, -1):
                if open_tags[idx] == tag:
                    del open_tags[idx:]
                    break
    return "".join(f"</{tag}>" for tag in reversed(open_tags))


def _truncate_html_utf16(text: str, max_units: int = 4096) -> str:
    """Truncate Telegram HTML safely by UTF-16 units with balanced closing tags."""
    raw = str(text or "")
    limit = max(0, int(max_units))
    if limit == 0:
        return ""
    if _utf16_len(raw) <= limit:
        return raw

    budget = limit
    while budget > 0:
        cut = _clean_html_cut(_truncate_utf16(raw, budget))
        closing = _closing_tags_for(cut)
        candidate = cut + closing
        if _utf16_len(candidate) <= limit:
            return candidate
        closing_units = _utf16_len(closing)
        next_budget = min(budget - 1, max(0, limit - closing_units))
        budget = next_budget
    return ""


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
                        raw_body = resp.read().decode("utf-8", errors="replace") if hasattr(resp, "read") else ""
                        try:
                            parsed = json.loads(raw_body) if raw_body.strip() else None
                        except json.JSONDecodeError:
                            parsed = None
                        if isinstance(parsed, dict) and parsed.get("ok") is True:
                            delivered = True
                            break
                        if isinstance(parsed, dict):
                            desc = str(parsed.get("description") or parsed)
                            err_code = parsed.get("error_code")
                            params = parsed.get("parameters")
                            ra = params.get("retry_after") if isinstance(params, dict) else None
                            last_exc = RuntimeError(f"Telegram API error (ok={parsed.get('ok')!r}): {desc}")
                            if err_code == 429 and isinstance(ra, (int, float)) and not isinstance(ra, bool) and ra > 0 and attempt < attempts:
                                time.sleep(float(min(max(1, int(ra)), 30)))
                                continue
                            if isinstance(err_code, int) and (err_code == 429 or 500 <= err_code < 600) and attempt < attempts:
                                if backoff > 0:
                                    time.sleep(backoff * attempt)
                                continue
                            break
                        last_exc = RuntimeError(f"Invalid Telegram JSON response (HTTP {status})")
                        if attempt >= attempts:
                            break
                        if backoff > 0:
                            time.sleep(backoff * attempt)
                        continue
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
