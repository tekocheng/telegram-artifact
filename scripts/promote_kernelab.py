#!/usr/bin/env python3
"""Verify and promote a published KerneLab APK release to the public Telegram channel.

Pure Python standard library implementation (zero external dependencies):
- Fetches release metadata for ``tekocheng/kernelab-releases`` (specific tag or ``latest``)
- Downloads the signed APK and ``SHA256SUMS.txt`` into an isolated temporary directory
- Verifies SHA-256 cryptographically before any Telegram upload
- Builds a minimalist zero-emoji HTML caption guaranteed within Telegram's 1024-char limit
- Uploads the verified APK to ``TELEGRAM_CHAT_ID`` with Releases / Web Hub buttons
- Sends a concise confirmation notice with channel link to ``TELEGRAM_ADMIN_CHAT_ID``
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fnmatch
import hashlib
import html
import http.client
import json
import os
import re
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import gh_http  # noqa: E402

DEFAULT_APP_REPO = "tekocheng/kernelab-releases"
PRIVATE_SOURCE_REPOS = frozenset({"tekocheng/kernelab"})
DEFAULT_HUB_URL = "https://tekocheng.github.io/kernel-builder/"
USER_AGENT = "kernelab-telegram-promoter/1.0"
VALID_TAG_RE = re.compile(r"^(?:latest|v?[0-9][0-9A-Za-z._-]{0,48})$")
VALID_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
SHASUM_LINE_RE = re.compile(r"^\s*([0-9a-fA-F]{64})\s+\*?([^\s]+)\s*$")
EMOJI_RE = re.compile(r"[\U0001F000-\U0001FAFF\u2139\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")
HTML_TAG_RE = re.compile(r"<[^>]+>")
APK_EXCLUDED_RE = re.compile(r"(?:^|[-_.])(?:debug|unsigned|androidtest|test)(?:[-_.]|\.apk$)", re.IGNORECASE)
APK_SIGNED_RE = re.compile(r"(?:^|[-_.])signed(?:[-_.]|\.apk$)", re.IGNORECASE)
APK_RELEASE_RE = re.compile(r"(?:^|[-_.])release(?:[-_.]|\.apk$)", re.IGNORECASE)
APK_UNIVERSAL_RE = re.compile(r"(?:^|[-_.])universal(?:[-_.]|\.apk$)", re.IGNORECASE)
APK_ARM64_RE = re.compile(r"(?:^|[-_.])(?:arm64-v8a|arm64|aarch64)(?:[-_.]|\.apk$)", re.IGNORECASE)
APK_OTHER_ABI_RE = re.compile(r"(?:^|[-_.])(?:armeabi-v7a|armeabi|x86_64|x86)(?:[-_.]|\.apk$)", re.IGNORECASE)


class TelegramApiError(RuntimeError):
    """Non-retryable Telegram Bot API error (ok: false or 4xx client error)."""

    def __init__(
        self,
        message: str,
        *,
        error_code: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.retry_after = retry_after


def strip_emojis(text: str) -> str:
    return EMOJI_RE.sub("", str(text or ""))


def sanitize_error(text: str, secrets: list[str]) -> str:
    out = str(text or "")
    for secret in secrets:
        s = str(secret or "").strip()
        if s and len(s) >= 6:
            out = out.replace(s, "[redacted]")
    return out


def validate_tag(tag: str) -> str:
    clean = str(tag or "").strip() or "latest"
    if not VALID_TAG_RE.match(clean):
        raise ValueError(f"Invalid KerneLab release tag: '{clean}'")
    return clean


def resolve_default_app_repo(env: dict[str, str] | os._Environ[str] | None = None) -> str:
    source = os.environ if env is None else env
    for key in ("KERNELAB_RELEASE_REPO", "KERNELAB_REPO"):
        val = str(source.get(key, "") or "").strip()
        if val:
            return val
    return DEFAULT_APP_REPO


def validate_repo(repo: str) -> str:
    clean = str(repo or "").strip() or DEFAULT_APP_REPO
    if not VALID_REPO_RE.match(clean):
        raise ValueError(f"Invalid repository format: '{clean}'")
    normalized = clean.lower().removesuffix(".git")
    if normalized in PRIVATE_SOURCE_REPOS:
        raise ValueError(
            f"Refused private source repository '{clean}'; use public release repository '{DEFAULT_APP_REPO}'."
        )
    return clean


def parse_sha256sums(text: str, filename: str) -> str:
    target = Path(filename).name
    for line in str(text or "").splitlines():
        m = SHASUM_LINE_RE.match(line)
        if not m:
            continue
        listed = Path(m.group(2).strip()).name
        if listed == target:
            return m.group(1).lower()
    return ""


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def format_size_mib(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "0.00 MiB"
    return f"{size_bytes / (1024.0 * 1024.0):.2f} MiB"


def _clean_markdown_bullet(line: str) -> str:
    text = strip_emojis(line).strip()
    text = re.sub(r"^[-*+]\s+", "", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\s*\([0-9a-f]{7,12}\)\s*$", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def extract_release_highlights(body: str, max_items: int = 4, max_len: int = 108) -> list[str]:
    """Extract concise non-boilerplate bullet highlights from GitHub release notes."""
    nested_bullets: list[str] = []
    top_bullets: list[str] = []
    in_code_block = False
    in_sha_section = False

    skip_prefixes = (
        "native kotlin",
        "signing mode:",
        "assisted-by:",
        "signed-off-by:",
        "sha-256",
        "bump base version",
    )

    for raw in str(body or "").splitlines():
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            continue
        if in_code_block or not stripped:
            continue
        if stripped.startswith("#"):
            in_sha_section = "sha-256" in stripped.lower()
            continue
        if in_sha_section:
            continue
        if not stripped.startswith(("- ", "* ")):
            continue

        is_indented = len(raw) - len(raw.lstrip(" \t")) >= 2
        cleaned = _clean_markdown_bullet(stripped)
        if not cleaned or len(cleaned) < 8:
            continue
        low = cleaned.lower()
        if any(low.startswith(p) for p in skip_prefixes):
            continue
        if len(cleaned) > max_len:
            cut = cleaned[: max_len - 3]
            if " " in cut:
                cut = cut.rsplit(" ", 1)[0]
            cleaned = cut.rstrip(" ,;:-(") + "..."
        bucket = nested_bullets if is_indented else top_bullets
        if cleaned not in bucket:
            bucket.append(cleaned)

    chosen = nested_bullets if nested_bullets else top_bullets
    return chosen[:max_items]


def _rendered_caption_len(html_text: str) -> int:
    plain = HTML_TAG_RE.sub("", html_text)
    return len(html.unescape(plain))


def build_public_caption(
    tag: str,
    apk_name: str,
    size_bytes: int,
    sha256_hex: str,
    highlights: list[str],
    note: str = "",
    max_chars: int = 1000,
) -> str:
    clean_tag = strip_emojis(tag).strip()
    display_ver = clean_tag if clean_tag.lower().startswith("v") else f"v{clean_tag}"
    clean_apk = strip_emojis(apk_name).strip()
    clean_sha = strip_emojis(sha256_hex).strip().lower()
    clean_note = strip_emojis(note).strip()
    if len(clean_note) > 180:
        clean_note = clean_note[:177].rstrip() + "..."

    items = [strip_emojis(h).strip() for h in highlights if strip_emojis(h).strip()]

    def render(cur_items: list[str], cur_note: str) -> str:
        lines: list[str] = [
            f"<b>KerneLab {html.escape(display_ver, quote=False)}</b>",
            "Android Companion App (Kotlin + Compose + Rust)",
        ]
        if cur_items:
            lines.append("")
            lines.append("<b>Changes:</b>")
            for item in cur_items:
                lines.append(f"- {html.escape(item, quote=False)}")
        if cur_note:
            lines.append("")
            lines.append(f"<b>Note:</b> {html.escape(cur_note, quote=False)}")
        lines.append("")
        lines.append(
            f"<b>APK:</b> <code>{html.escape(clean_apk, quote=False)}</code> ({format_size_mib(size_bytes)})"
        )
        lines.append(f"<b>SHA-256:</b> <code>{html.escape(clean_sha, quote=False)}</code>")
        lines.append("<b>Edition:</b> Free Core + Optional Pro (Offline Ed25519)")
        return "\n".join(lines)

    caption = render(items, clean_note)
    while _rendered_caption_len(caption) > max_chars and items:
        items = items[:-1]
        caption = render(items, clean_note)
    if _rendered_caption_len(caption) > max_chars and clean_note:
        caption = render(items, clean_note[:80].rstrip() + "...")
    return caption


def build_public_reply_markup(app_repo: str, tag: str, hub_url: str = DEFAULT_HUB_URL) -> dict[str, Any]:
    clean_repo = validate_repo(app_repo)
    clean_tag = str(tag).strip()
    release_url = f"https://github.com/{clean_repo}/releases/tag/{urllib.parse.quote(clean_tag, safe='')}"
    row = [
        {"text": "Releases", "url": release_url},
    ]
    if hub_url.startswith(("https://", "http://")):
        row.append({"text": "Web Hub", "url": hub_url})
    return {"inline_keyboard": [row]}


def build_channel_message_link(chat_id: str, message_id: int | None, username: str = "") -> str:
    if not message_id or message_id <= 0:
        return ""
    uname = str(username or "").strip().lstrip("@")
    if uname:
        return f"https://t.me/{uname}/{message_id}"
    cid = str(chat_id or "").strip()
    if cid.startswith("-100") and cid[4:].isdigit():
        return f"https://t.me/c/{cid[4:]}/{message_id}"
    return ""


def build_multipart_form_data(
    fields: dict[str, str],
    file_field: str,
    file_name: str,
    file_bytes: bytes,
    content_type: str = "application/vnd.android.package-archive",
) -> tuple[bytes, str]:
    boundary = f"----KerneLabBoundary{uuid.uuid4().hex}"
    parts: list[bytes] = []
    for key, val in fields.items():
        parts.append(f"--{boundary}\r\n".encode("utf-8"))
        parts.append(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode("utf-8"))
        parts.append(str(val).encode("utf-8"))
        parts.append(b"\r\n")

    safe_fname = Path(file_name).name.replace('"', "_")
    parts.append(f"--{boundary}\r\n".encode("utf-8"))
    parts.append(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{safe_fname}"\r\n'.encode("utf-8")
    )
    parts.append(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
    parts.append(file_bytes)
    parts.append(b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _is_timeout_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return True
        if "timed out" in str(reason or exc).lower():
            return True
    return "timed out" in str(exc).lower()


def _is_retryable_http_error(exc: Exception) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or 500 <= exc.code < 600
    return isinstance(exc, (urllib.error.URLError, http.client.HTTPException, TimeoutError, socket.timeout, OSError))


def _extract_retry_after(headers: Any = None, body_text: str = "") -> float | None:
    if body_text:
        try:
            parsed = json.loads(body_text)
            if isinstance(parsed, dict):
                params = parsed.get("parameters")
                if isinstance(params, dict) and params.get("retry_after") is not None:
                    val = float(params["retry_after"])
                    if val > 0:
                        return min(max(1.0, val), 60.0)
        except Exception:
            pass
    if headers is not None:
        raw = headers.get("Retry-After")
        if raw is not None:
            try:
                val = float(str(raw).strip())
                if val > 0:
                    return min(max(1.0, val), 60.0)
            except ValueError:
                pass
    return None


def _retry_delay(attempt: int, backoff: float, exc: Exception, body_text: str = "") -> float:
    if isinstance(exc, urllib.error.HTTPError):
        ra = _extract_retry_after(exc.headers, body_text)
        if ra is not None:
            return ra
    return max(0.0, backoff * attempt)


def parse_validated_telegram_targets(raw_chat_ids: str, default_topic: str = "") -> list[tuple[str, str]]:
    """Parse Telegram chat[:topic] targets using gh_http and validate topic IDs strictly."""
    clean_default = str(default_topic or "").strip()
    if clean_default and not clean_default.isdigit():
        raise ValueError(f"Invalid Telegram topic ID: '{clean_default}' (expected numeric ID)")
    raw_targets = gh_http.parse_telegram_targets(str(raw_chat_ids or ""), clean_default)
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for chat_id, topic in raw_targets:
        cid = str(chat_id or "").strip()
        tid = str(topic or "").strip()
        if not cid:
            continue
        if ":" in cid:
            raise ValueError(f"Invalid Telegram target '{cid}': topic ID must be numeric")
        if tid and not tid.isdigit():
            raise ValueError(f"Invalid Telegram topic ID: '{tid}' (expected numeric ID)")
        pair = (cid, tid)
        if pair not in seen:
            seen.add(pair)
            out.append(pair)
    return out


def select_apk_asset(
    assets: list[dict[str, Any]],
    *,
    repo: str = "",
    tag: str = "",
    apk_filter: str = "",
) -> dict[str, Any]:
    """Deterministically select a single signed release APK, failing closed on ambiguity."""
    apk_assets = [
        a for a in (assets or [])
        if isinstance(a, dict) and str(a.get("name", "")).lower().endswith(".apk")
    ]
    if not apk_assets:
        raise RuntimeError(f"No .apk asset found in {repo} release {tag}.")

    clean_filter = str(apk_filter or "").strip()
    if clean_filter:
        has_glob = any(ch in clean_filter for ch in "*?[")
        filtered = []
        for asset in apk_assets:
            name = Path(str(asset.get("name", ""))).name
            if has_glob:
                matched = fnmatch.fnmatch(name.lower(), clean_filter.lower())
            else:
                matched = clean_filter.lower() in name.lower()
            if matched:
                filtered.append(asset)
        if not filtered:
            raise RuntimeError(
                f"No .apk asset matching filter '{clean_filter}' found in {repo} release {tag}."
            )
        if len(filtered) == 1:
            return filtered[0]
        candidates = filtered
    else:
        candidates = [
            a for a in apk_assets
            if not APK_EXCLUDED_RE.search(Path(str(a.get("name", ""))).name)
        ]
        if not candidates:
            excluded_names = ", ".join(Path(str(a.get("name", ""))).name for a in apk_assets)
            raise RuntimeError(
                f"No signed non-debug release .apk asset found in {repo} release {tag} (excluded: {excluded_names})."
            )

    if len(candidates) == 1:
        return candidates[0]

    def _score(asset: dict[str, Any]) -> tuple[int, int, int]:
        name = Path(str(asset.get("name", ""))).name
        is_signed = 1 if APK_SIGNED_RE.search(name) else 0
        is_release = 1 if APK_RELEASE_RE.search(name) else 0
        if APK_UNIVERSAL_RE.search(name):
            arch_rank = 2
        elif APK_ARM64_RE.search(name):
            arch_rank = 1
        elif APK_OTHER_ABI_RE.search(name):
            arch_rank = -1
        else:
            arch_rank = 0
        return (is_signed, is_release, arch_rank)

    scored = [(asset, _score(asset)) for asset in candidates]
    best_score = max(score for _, score in scored)
    best = [asset for asset, score in scored if score == best_score]
    if len(best) == 1:
        return best[0]

    ambiguous_names = ", ".join(sorted(Path(str(a.get("name", ""))).name for a in best))
    raise RuntimeError(
        f"Ambiguous multiple release APK assets in {repo} release {tag}: {ambiguous_names}; "
        "specify --apk-pattern to select one."
    )


def load_promote_state(state_file: str | Path | None) -> dict[str, Any]:
    empty: dict[str, Any] = {"v": 1, "promoted": {}}
    if not state_file:
        return empty
    path = Path(state_file)
    if not path.is_file():
        return empty
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("promoted"), dict):
            return {"v": int(raw.get("v") or 1), "promoted": dict(raw["promoted"])}
    except (OSError, json.JSONDecodeError, ValueError):
        return empty
    return empty


def save_promote_state(state_file: str | Path | None, state: dict[str, Any]) -> None:
    if not state_file:
        return
    path = Path(state_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp_path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def find_promoted_record(
    state: dict[str, Any],
    repo: str,
    tag: str,
    sha256_hex: str,
) -> dict[str, Any] | None:
    promoted = state.get("promoted")
    if not isinstance(promoted, dict):
        return None
    target_sha = str(sha256_hex or "").strip().lower()
    key = f"{repo}@{tag}"
    direct = promoted.get(key)
    if (
        isinstance(direct, dict)
        and str(direct.get("repo") or "").strip() == repo
        and str(direct.get("tag") or "").strip() == tag
        and str(direct.get("sha256") or "").strip().lower() == target_sha
    ):
        return direct
    for rec in promoted.values():
        if (
            isinstance(rec, dict)
            and str(rec.get("repo") or "").strip() == repo
            and str(rec.get("tag") or "").strip() == tag
            and str(rec.get("sha256") or "").strip().lower() == target_sha
        ):
            return rec
    return None


def record_promoted_release(
    state: dict[str, Any],
    *,
    repo: str,
    tag: str,
    sha256_hex: str,
    apk_name: str,
    channel_posts: list[dict[str, Any]],
) -> dict[str, Any]:
    promoted = state.setdefault("promoted", {})
    key = f"{repo}@{tag}"
    entry = {
        "repo": repo,
        "tag": tag,
        "sha256": str(sha256_hex or "").strip().lower(),
        "apk_name": apk_name,
        "promoted_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "targets": channel_posts,
    }
    promoted[key] = entry
    return state


def http_get_json(
    url: str,
    token: str = "",
    *,
    timeout: int = 30,
    retries: int = 3,
    backoff: float = 1.5,
) -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    attempts = max(1, retries)
    last_err: Exception | None = None
    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            if not _is_retryable_http_error(exc) or attempt >= attempts:
                raise
            last_err = exc
            delay = _retry_delay(attempt, backoff, exc)
            if delay > 0:
                time.sleep(delay)
    assert last_err is not None
    raise last_err


def http_download_file(
    url: str,
    dest: Path,
    token: str = "",
    *,
    timeout: int = 120,
    retries: int = 3,
    backoff: float = 1.5,
) -> None:
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    attempts = max(1, retries)
    last_err: Exception | None = None
    part_path = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.part")
    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp, part_path.open("wb") as out:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
            os.replace(part_path, dest)
            return
        except Exception as exc:
            if part_path.exists():
                try:
                    part_path.unlink()
                except OSError:
                    pass
            if not _is_retryable_http_error(exc) or attempt >= attempts:
                raise
            last_err = exc
            delay = _retry_delay(attempt, backoff, exc)
            if delay > 0:
                time.sleep(delay)
    assert last_err is not None
    raise last_err


def telegram_post(
    bot_token: str,
    method: str,
    data: bytes,
    content_type: str,
    timeout: int = 120,
    retries: int = 3,
    retry_on_timeout: bool | None = None,
) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{bot_token}/{method}"
    allow_timeout_retry = (method != "sendDocument") if retry_on_timeout is None else bool(retry_on_timeout)
    attempts = max(1, retries)
    last_err: Exception | None = None
    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": content_type, "User-Agent": USER_AGENT},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            if isinstance(payload, dict) and payload.get("ok"):
                return payload
            err_code = payload.get("error_code") if isinstance(payload, dict) else None
            desc = str((payload.get("description") if isinstance(payload, dict) else "") or "unknown Telegram API error")
            params = payload.get("parameters") if isinstance(payload, dict) and isinstance(payload.get("parameters"), dict) else {}
            raw_ra = params.get("retry_after")
            retry_after: float | None = None
            if raw_ra is not None:
                try:
                    val = float(raw_ra)
                    if val > 0:
                        retry_after = min(max(1.0, val), 60.0)
                except (TypeError, ValueError):
                    retry_after = None
            if err_code == 429 and attempt < attempts:
                time.sleep(retry_after if retry_after is not None else min(2 * attempt, 6))
                last_err = TelegramApiError(
                    sanitize_error(f"Telegram {method} failed: {desc}", [bot_token]),
                    error_code=429,
                    retry_after=retry_after,
                )
                continue
            raise TelegramApiError(
                sanitize_error(f"Telegram {method} failed: {desc}", [bot_token]),
                error_code=int(err_code) if isinstance(err_code, int) else None,
                retry_after=retry_after,
            )
        except TelegramApiError:
            raise
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            retry_after = _extract_retry_after(exc.headers, err_body)
            if exc.code == 429 and attempt < attempts:
                time.sleep(retry_after if retry_after is not None else min(2 * attempt, 6))
                last_err = exc
                continue
            if exc.code in (500, 502, 503, 504) and attempt < attempts:
                time.sleep(min(2 * attempt, 6))
                last_err = exc
                continue
            err_msg = sanitize_error(f"Telegram {method} HTTP {exc.code}: {err_body[:300]}", [bot_token])
            if 400 <= exc.code < 500:
                raise TelegramApiError(err_msg, error_code=exc.code, retry_after=retry_after) from None
            raise RuntimeError(err_msg) from None
        except Exception as exc:
            if _is_timeout_error(exc) and not allow_timeout_retry:
                raise RuntimeError(
                    sanitize_error(
                        f"Telegram {method} timed out (not retrying to avoid duplicate post): {exc}",
                        [bot_token],
                    )
                ) from None
            if attempt < attempts:
                time.sleep(min(2 * attempt, 6))
                last_err = exc
                continue
            raise RuntimeError(sanitize_error(str(exc), [bot_token])) from None
    raise RuntimeError(sanitize_error(str(last_err or "Telegram request failed"), [bot_token]))


def fetch_kernelab_release(app_repo: str, tag: str, gh_token: str = "") -> dict[str, Any]:
    clean_repo = validate_repo(app_repo)
    clean_tag = validate_tag(tag)
    clean_token = str(gh_token or "").strip()
    if clean_tag == "latest":
        url = f"https://api.github.com/repos/{clean_repo}/releases/latest"
    else:
        url = f"https://api.github.com/repos/{clean_repo}/releases/tags/{urllib.parse.quote(clean_tag, safe='')}"
    try:
        return http_get_json(url, token=clean_token)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 404) and clean_token:
            return http_get_json(url, token="")
        raise


def promote_kernelab_release(
    *,
    app_repo: str,
    tag: str,
    bot_token: str,
    public_chat_id: str,
    admin_chat_id: str = "",
    topic_id: str = "",
    note: str = "",
    hub_url: str = DEFAULT_HUB_URL,
    gh_token: str = "",
    dry_run: bool = False,
    state_file: str | Path | None = None,
    force: bool = False,
    apk_filter: str = "",
) -> dict[str, Any]:
    clean_repo = validate_repo(app_repo)
    clean_tag = validate_tag(tag)

    release = fetch_kernelab_release(clean_repo, clean_tag, gh_token=gh_token)
    if release.get("draft"):
        raise RuntimeError(f"Refused to promote draft release '{release.get('tag_name', clean_tag)}'.")

    resolved_tag = str(release.get("tag_name") or clean_tag).strip()
    assets = release.get("assets") or []
    apk_asset = select_apk_asset(assets, repo=clean_repo, tag=resolved_tag, apk_filter=apk_filter)
    sha_asset = next((a for a in assets if str(a.get("name", "")).lower() == "sha256sums.txt"), None)

    if not sha_asset:
        raise RuntimeError(f"No SHA256SUMS.txt asset found in {clean_repo} release {resolved_tag}; refusing unverified upload.")

    apk_name = Path(str(apk_asset["name"])).name
    apk_url = str(apk_asset["browser_download_url"])
    sha_url = str(sha_asset["browser_download_url"])

    with tempfile.TemporaryDirectory(prefix="kernelab-promote-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        apk_path = tmp_path / apk_name
        sha_path = tmp_path / "SHA256SUMS.txt"

        http_download_file(sha_url, sha_path)
        sha_text = sha_path.read_text(encoding="utf-8", errors="replace")
        expected_sha = parse_sha256sums(sha_text, apk_name)
        if not expected_sha:
            raise RuntimeError(f"APK '{apk_name}' not listed in SHA256SUMS.txt for {resolved_tag}.")

        http_download_file(apk_url, apk_path)
        actual_sha = compute_file_sha256(apk_path)
        if actual_sha != expected_sha:
            raise RuntimeError(
                f"SHA-256 mismatch for {apk_name}: expected {expected_sha}, got {actual_sha}."
            )

        apk_bytes = apk_path.read_bytes()
        size_bytes = len(apk_bytes)
        highlights = extract_release_highlights(str(release.get("body") or ""))
        caption = build_public_caption(
            tag=resolved_tag,
            apk_name=apk_name,
            size_bytes=size_bytes,
            sha256_hex=actual_sha,
            highlights=highlights,
            note=note,
        )
        reply_markup = build_public_reply_markup(clean_repo, resolved_tag, hub_url=hub_url)

        summary: dict[str, Any] = {
            "repo": clean_repo,
            "tag": resolved_tag,
            "apk_name": apk_name,
            "size_bytes": size_bytes,
            "sha256": actual_sha,
            "caption": caption,
            "reply_markup": reply_markup,
            "dry_run": dry_run,
            "skipped_duplicate": False,
            "channel_message_id": None,
            "channel_link": "",
            "channel_posts": [],
        }

        if dry_run:
            return summary

        state = load_promote_state(state_file)
        if state_file and not force:
            existing = find_promoted_record(state, clean_repo, resolved_tag, actual_sha)
            if existing is not None:
                prev_targets = existing.get("targets") if isinstance(existing.get("targets"), list) else []
                summary["skipped_duplicate"] = True
                summary["channel_posts"] = prev_targets
                if prev_targets and isinstance(prev_targets[0], dict):
                    summary["channel_message_id"] = prev_targets[0].get("message_id")
                    summary["channel_link"] = str(prev_targets[0].get("link") or "")
                return summary

        public_targets = parse_validated_telegram_targets(public_chat_id, topic_id)
        if not bot_token or not public_targets:
            raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required for public promotion.")

        channel_posts: list[dict[str, Any]] = []
        for target_chat_id, target_topic_id in public_targets:
            fields: dict[str, str] = {
                "chat_id": target_chat_id,
                "caption": caption,
                "parse_mode": "HTML",
                "reply_markup": json.dumps(reply_markup, separators=(",", ":")),
            }
            if target_topic_id:
                fields["message_thread_id"] = target_topic_id

            body_bytes, content_type = build_multipart_form_data(
                fields=fields,
                file_field="document",
                file_name=apk_name,
                file_bytes=apk_bytes,
            )
            resp = telegram_post(bot_token, "sendDocument", body_bytes, content_type)
            result = resp.get("result") or {}
            msg_id = result.get("message_id")
            chat_obj = result.get("chat") or {}
            link = build_channel_message_link(
                chat_id=str(chat_obj.get("id") or target_chat_id),
                message_id=msg_id,
                username=str(chat_obj.get("username") or ""),
            )
            channel_posts.append(
                {
                    "chat_id": target_chat_id,
                    "topic_id": target_topic_id,
                    "message_id": msg_id,
                    "link": link,
                }
            )

        summary["channel_posts"] = channel_posts
        if channel_posts:
            summary["channel_message_id"] = channel_posts[0]["message_id"]
            summary["channel_link"] = channel_posts[0]["link"]

        if state_file:
            record_promoted_release(
                state,
                repo=clean_repo,
                tag=resolved_tag,
                sha256_hex=actual_sha,
                apk_name=apk_name,
                channel_posts=channel_posts,
            )
            save_promote_state(state_file, state)

        public_target_set = set(public_targets)
        admin_targets = [
            pair
            for pair in parse_validated_telegram_targets(admin_chat_id, "")
            if pair not in public_target_set
        ]
        if admin_targets:
            primary_link = summary["channel_link"]
            notice_lines = [
                f"<b>KerneLab Promoted to Public</b> — <code>{html.escape(resolved_tag, quote=False)}</code>",
                f"APK: <code>{html.escape(apk_name, quote=False)}</code> ({format_size_mib(size_bytes)})",
                f"SHA-256: <code>{actual_sha[:16]}...</code> (verified)",
            ]
            for admin_cid, admin_topic in admin_targets:
                admin_payload: dict[str, Any] = {
                    "chat_id": admin_cid,
                    "text": "\n".join(notice_lines),
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                }
                if admin_topic:
                    admin_payload["message_thread_id"] = int(admin_topic)
                if primary_link:
                    admin_payload["reply_markup"] = {
                        "inline_keyboard": [[{"text": "View Channel Post", "url": primary_link}]]
                    }
                try:
                    telegram_post(
                        bot_token,
                        "sendMessage",
                        json.dumps(admin_payload).encode("utf-8"),
                        "application/json",
                        timeout=30,
                    )
                except Exception as exc:
                    print(f"Warning: admin confirmation DM failed: {sanitize_error(str(exc), [bot_token])}", file=sys.stderr)

        return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Promote a signed KerneLab APK release to Telegram public channel.")
    parser.add_argument("--repo", default=resolve_default_app_repo())
    parser.add_argument("--tag", default="latest")
    parser.add_argument("--note", default="")
    parser.add_argument("--hub-url", default=os.environ.get("KERNEL_HUB_URL", DEFAULT_HUB_URL))
    parser.add_argument("--chat-id", default=os.environ.get("TELEGRAM_CHAT_ID", ""))
    parser.add_argument("--admin-chat-id", default=os.environ.get("TELEGRAM_ADMIN_CHAT_ID", ""))
    parser.add_argument("--topic-id", default=os.environ.get("TELEGRAM_TOPIC_ID", ""))
    parser.add_argument("--state-file", default=os.environ.get("KERNELAB_PROMOTE_STATE_FILE", ""))
    parser.add_argument("--apk-pattern", default=os.environ.get("KERNELAB_APK_PATTERN", ""))
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    gh_token = os.environ.get("GH_TOKEN", "").strip()

    try:
        res = promote_kernelab_release(
            app_repo=args.repo,
            tag=args.tag,
            bot_token=bot_token,
            public_chat_id=args.chat_id.strip(),
            admin_chat_id=args.admin_chat_id.strip(),
            topic_id=args.topic_id.strip(),
            note=args.note,
            hub_url=args.hub_url,
            gh_token=gh_token,
            dry_run=args.dry_run,
            state_file=args.state_file.strip() or None,
            force=args.force,
            apk_filter=args.apk_pattern.strip(),
        )
    except Exception as exc:
        print(f"ERROR: {sanitize_error(str(exc), [bot_token, gh_token])}", file=sys.stderr)
        return 1

    print(f"Verified {res['apk_name']} ({format_size_mib(res['size_bytes'])}) SHA-256={res['sha256']}")
    if res["dry_run"]:
        print("--- DRY RUN CAPTION ---")
        print(res["caption"])
        print("--- DRY RUN BUTTONS ---")
        print(json.dumps(res["reply_markup"], indent=2))
    elif res.get("skipped_duplicate"):
        print(
            f"Skipped duplicate promotion for {res['repo']}@{res['tag']} "
            f"(SHA-256={res['sha256'][:16]}... already promoted; pass --force to re-post)."
        )
    else:
        print(f"Published to public channel (message_id={res['channel_message_id']}, link={res['channel_link'] or 'n/a'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
