#!/usr/bin/env python3
"""Verify and promote a published KerneLab APK release to the public Telegram channel.

Pure Python standard library implementation (zero external dependencies):
- Fetches release metadata for ``tekocheng/kernelab`` (specific tag or ``latest``)
- Downloads the signed APK and ``SHA256SUMS.txt`` into an isolated temporary directory
- Verifies SHA-256 cryptographically before any Telegram upload
- Builds a minimalist zero-emoji HTML caption guaranteed within Telegram's 1024-char limit
- Uploads the verified APK to ``TELEGRAM_CHAT_ID`` with Releases / Source / Web Hub buttons
- Sends a concise confirmation notice with channel link to ``TELEGRAM_ADMIN_CHAT_ID``
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

DEFAULT_APP_REPO = "tekocheng/kernelab"
DEFAULT_HUB_URL = "https://tekocheng.github.io/kernel-builder/"
USER_AGENT = "kernelab-telegram-promoter/1.0"
VALID_TAG_RE = re.compile(r"^(?:latest|v?[0-9][0-9A-Za-z._-]{0,48})$")
VALID_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
SHASUM_LINE_RE = re.compile(r"^\s*([0-9a-fA-F]{64})\s+\*?([^\s]+)\s*$")
EMOJI_RE = re.compile(r"[\U0001F000-\U0001FAFF\u2139\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")
HTML_TAG_RE = re.compile(r"<[^>]+>")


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


def validate_repo(repo: str) -> str:
    clean = str(repo or "").strip() or DEFAULT_APP_REPO
    if not VALID_REPO_RE.match(clean):
        raise ValueError(f"Invalid repository format: '{clean}'")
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
        lines.append("<b>License:</b> GNU GPL-3.0")
        return "\n".join(lines)

    caption = render(items, clean_note)
    while _rendered_caption_len(caption) > max_chars and items:
        items = items[:-1]
        caption = render(items, clean_note)
    if _rendered_caption_len(caption) > max_chars and clean_note:
        caption = render(items, clean_note[:80].rstrip() + "...")
    return caption


def build_public_reply_markup(app_repo: str, tag: str, hub_url: str = DEFAULT_HUB_URL) -> dict[str, Any]:
    clean_tag = str(tag).strip()
    release_url = f"https://github.com/{app_repo}/releases/tag/{urllib.parse.quote(clean_tag, safe='')}"
    source_url = f"https://github.com/{app_repo}"
    row = [
        {"text": "Releases", "url": release_url},
        {"text": "Source", "url": source_url},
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


def http_get_json(url: str, token: str = "") -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_download_file(url: str, dest: Path, token: str = "") -> None:
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=120) as resp, dest.open("wb") as out:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            out.write(chunk)


def telegram_post(
    bot_token: str,
    method: str,
    data: bytes,
    content_type: str,
    timeout: int = 120,
    retries: int = 3,
) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{bot_token}/{method}"
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": content_type, "User-Agent": USER_AGENT},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            if payload.get("ok"):
                return payload
            desc = str(payload.get("description") or "unknown Telegram API error")
            raise RuntimeError(f"Telegram {method} failed: {desc}")
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(min(2 * attempt, 6))
                last_err = exc
                continue
            raise RuntimeError(
                sanitize_error(f"Telegram {method} HTTP {exc.code}: {err_body[:300]}", [bot_token])
            ) from None
        except Exception as exc:
            if attempt < retries:
                time.sleep(min(2 * attempt, 6))
                last_err = exc
                continue
            raise RuntimeError(sanitize_error(str(exc), [bot_token])) from None
    raise RuntimeError(sanitize_error(str(last_err or "Telegram request failed"), [bot_token]))


def fetch_kernelab_release(app_repo: str, tag: str, gh_token: str = "") -> dict[str, Any]:
    if tag == "latest":
        url = f"https://api.github.com/repos/{app_repo}/releases/latest"
    else:
        url = f"https://api.github.com/repos/{app_repo}/releases/tags/{urllib.parse.quote(tag, safe='')}"
    try:
        return http_get_json(url, token=gh_token)
    except urllib.error.HTTPError as exc:
        if exc.code == 403 and gh_token:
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
) -> dict[str, Any]:
    clean_repo = validate_repo(app_repo)
    clean_tag = validate_tag(tag)

    release = fetch_kernelab_release(clean_repo, clean_tag, gh_token=gh_token)
    if release.get("draft"):
        raise RuntimeError(f"Refused to promote draft release '{release.get('tag_name', clean_tag)}'.")

    resolved_tag = str(release.get("tag_name") or clean_tag).strip()
    assets = release.get("assets") or []
    apk_asset = next((a for a in assets if str(a.get("name", "")).lower().endswith(".apk")), None)
    sha_asset = next((a for a in assets if str(a.get("name", "")).lower() == "sha256sums.txt"), None)

    if not apk_asset:
        raise RuntimeError(f"No .apk asset found in {clean_repo} release {resolved_tag}.")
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
            "channel_message_id": None,
            "channel_link": "",
        }

        if dry_run:
            return summary

        if not bot_token or not public_chat_id:
            raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required for public promotion.")

        fields: dict[str, str] = {
            "chat_id": public_chat_id,
            "caption": caption,
            "parse_mode": "HTML",
            "reply_markup": json.dumps(reply_markup, separators=(",", ":")),
        }
        if topic_id.strip():
            fields["message_thread_id"] = topic_id.strip()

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
            chat_id=str(chat_obj.get("id") or public_chat_id),
            message_id=msg_id,
            username=str(chat_obj.get("username") or ""),
        )
        summary["channel_message_id"] = msg_id
        summary["channel_link"] = link

        if admin_chat_id.strip() and admin_chat_id.strip() != public_chat_id.strip():
            notice_lines = [
                f"<b>KerneLab Promoted to Public</b> — <code>{html.escape(resolved_tag, quote=False)}</code>",
                f"APK: <code>{html.escape(apk_name, quote=False)}</code> ({format_size_mib(size_bytes)})",
                f"SHA-256: <code>{actual_sha[:16]}...</code> (verified)",
            ]
            admin_payload: dict[str, Any] = {
                "chat_id": admin_chat_id.strip(),
                "text": "\n".join(notice_lines),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            if link:
                admin_payload["reply_markup"] = {
                    "inline_keyboard": [[{"text": "View Channel Post", "url": link}]]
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
    parser.add_argument("--repo", default=os.environ.get("KERNELAB_REPO", DEFAULT_APP_REPO))
    parser.add_argument("--tag", default="latest")
    parser.add_argument("--note", default="")
    parser.add_argument("--hub-url", default=os.environ.get("KERNEL_HUB_URL", DEFAULT_HUB_URL))
    parser.add_argument("--chat-id", default=os.environ.get("TELEGRAM_CHAT_ID", ""))
    parser.add_argument("--admin-chat-id", default=os.environ.get("TELEGRAM_ADMIN_CHAT_ID", ""))
    parser.add_argument("--topic-id", default=os.environ.get("TELEGRAM_TOPIC_ID", ""))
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
    else:
        print(f"Published to public channel (message_id={res['channel_message_id']}, link={res['channel_link'] or 'n/a'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
