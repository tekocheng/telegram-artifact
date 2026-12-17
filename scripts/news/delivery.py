from __future__ import annotations

import hashlib
import http.client
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

try:
    import gh_http
except ImportError:  # package import (scripts.news.*)
    from .. import gh_http

from .common import (
    ADMIN_BUILD_ACTION_BUTTONS,
    DEFAULT_USER_AGENT,
    NewsPost,
    apply_feed_topic,
    esc_attr,
    esc_text,
    sanitize_public_text,
    sanitize_public_url,
    target_storage_key,
    utc_now_iso,
    utf16_len,
)


MAX_TELEGRAM_RETRY_AFTER = 120
MAX_ADMIN_ALERT_LINES = 15


def _telegram_api_post(
    bot_token: str,
    method: str,
    payload: dict[str, Any],
    *,
    poster: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{bot_token}/{method}"
    attempts = 3
    last_err: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            if poster is not None:
                resp_obj = poster(url, payload)
            else:
                body = json.dumps(payload).encode("utf-8")
                req = urllib.request.Request(
                    url,
                    data=body,
                    method="POST",
                    headers={"Content-Type": "application/json", "User-Agent": DEFAULT_USER_AGENT},
                )
                with urllib.request.urlopen(req, timeout=25) as resp:
                    resp_obj = json.loads(resp.read().decode("utf-8", errors="replace"))
            if isinstance(resp_obj, dict) and resp_obj.get("ok") is False:
                params = resp_obj.get("parameters") if isinstance(resp_obj.get("parameters"), dict) else {}
                retry_after = int(params.get("retry_after") or 0)
                if resp_obj.get("error_code") == 429 and retry_after > 0:
                    if retry_after > MAX_TELEGRAM_RETRY_AFTER:
                        raise RuntimeError(
                            f"Telegram 429 retry_after={retry_after}s exceeds {MAX_TELEGRAM_RETRY_AFTER}s ceiling on {method}: "
                            f"{resp_obj.get('description') or resp_obj}"
                        )
                    if attempt < attempts:
                        time.sleep(min(retry_after + 1, MAX_TELEGRAM_RETRY_AFTER))
                        continue
                raise RuntimeError(f"Telegram API error on {method}: {resp_obj.get('description') or resp_obj}")
            return resp_obj if isinstance(resp_obj, dict) else {"ok": True}
        except urllib.error.HTTPError as exc:
            last_err = exc
            raw_err = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            if exc.code == 429:
                retry_after = 2
                try:
                    err_json = json.loads(raw_err)
                    if isinstance(err_json, dict) and isinstance(err_json.get("parameters"), dict):
                        retry_after = int(err_json["parameters"].get("retry_after") or retry_after)
                except Exception:  # noqa: BLE001
                    if exc.headers is not None:
                        hdr_ra = exc.headers.get("Retry-After")
                        if hdr_ra and hdr_ra.strip().isdigit():
                            retry_after = int(hdr_ra.strip())
                if retry_after > MAX_TELEGRAM_RETRY_AFTER:
                    raise RuntimeError(
                        f"Telegram HTTP 429 retry_after={retry_after}s exceeds {MAX_TELEGRAM_RETRY_AFTER}s ceiling on {method}: {raw_err[:240]}"
                    ) from exc
                if attempt < attempts:
                    time.sleep(min(max(1, retry_after) + 1, MAX_TELEGRAM_RETRY_AFTER))
                    continue
            if 500 <= exc.code < 600 and attempt < attempts:
                time.sleep(1.5 * attempt)
                continue
            raise RuntimeError(f"Telegram HTTP {exc.code} on {method}: {raw_err[:240]}") from exc
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            last_err = exc
            if attempt >= attempts:
                raise
            time.sleep(1.5 * attempt)
    assert last_err is not None
    raise last_err


def send_news_post(
    bot_token: str,
    targets: list[tuple[str, str]],
    post: NewsPost,
    *,
    poster: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    post_delay: float = 1.0,
) -> int:
    """Publish a NewsPost to all configured Telegram targets, falling back from sendPhoto to sendMessage."""
    clean_token = str(bot_token or "").strip()
    if not clean_token or not targets or not post.text.strip():
        return 0

    sent = 0
    for idx, (chat_id, topic_id) in enumerate(targets):
        if idx > 0 and post_delay > 0:
            time.sleep(min(post_delay, 2.0))

        thread_val: int | str | None = int(topic_id) if str(topic_id).isdigit() else (topic_id or None)
        delivered = False

        if post.photo_url and utf16_len(post.text) <= 1024:
            photo_payload: dict[str, Any] = {
                "chat_id": chat_id,
                "photo": post.photo_url,
                "caption": post.text,
                "parse_mode": "HTML",
            }
            if thread_val is not None:
                photo_payload["message_thread_id"] = thread_val
            if post.silent:
                photo_payload["disable_notification"] = True
            try:
                _telegram_api_post(clean_token, "sendPhoto", photo_payload, poster=poster)
                delivered = True
            except Exception as exc:  # noqa: BLE001 - automatically fall back to sendMessage
                print(f"::warning::sendPhoto failed for {post.feed_id}, falling back to sendMessage: {exc}", file=sys.stderr)

        if not delivered:
            safe_text = gh_http._truncate_html_utf16(post.text, 4096)
            msg_payload: dict[str, Any] = {
                "chat_id": chat_id,
                "text": safe_text,
                "parse_mode": "HTML",
                "link_preview_options": post.link_preview_options,
            }
            if thread_val is not None:
                msg_payload["message_thread_id"] = thread_val
            if post.silent:
                msg_payload["disable_notification"] = True
            try:
                _telegram_api_post(clean_token, "sendMessage", msg_payload, poster=poster)
                delivered = True
            except Exception as exc:  # noqa: BLE001
                print(f"::warning::sendMessage failed for {post.feed_id} -> {chat_id}: {exc}", file=sys.stderr)

        if delivered:
            sent += 1

    return sent


def render_tools_directory(
    feeds: list[dict[str, Any]],
    state: dict[str, Any],
    *,
    title: str = "Latest APK & Tools Directory",
    self_repo: str = "",
) -> str:
    """Render minimalist pinned directory HTML ordering tools as in news-feeds.json."""
    safe_title = sanitize_public_text(title, self_repo) or "Latest APK & Tools Directory"
    dir_items = state.get("directory_items") if isinstance(state.get("directory_items"), dict) else {}
    muted_set = {str(x).strip().lower() for x in (state.get("muted_feeds") or [])}

    lines = [f"<b>{esc_text(safe_title)}</b>", ""]
    count = 0
    for feed in feeds:
        if not bool(feed.get("directory", False)):
            continue
        fid = str(feed.get("id") or "").strip()
        if not fid or fid.lower() in muted_set:
            continue
        item = dir_items.get(fid)
        if not isinstance(item, dict) or not item.get("version"):
            continue
        count += 1
        it_title = sanitize_public_text(str(item.get("title") or fid), self_repo)
        ver = sanitize_public_text(str(item.get("version") or ""), self_repo)
        rel_url = sanitize_public_url(item.get("release_url"), self_repo)
        dl_label = sanitize_public_text(str(item.get("download_label") or ""), self_repo)
        dl_url = sanitize_public_url(item.get("download_url"), self_repo)

        ver_part = f'<a href="{esc_attr(rel_url)}">{esc_text(ver)}</a>' if rel_url else esc_text(ver)
        dl_part = f' | <a href="{esc_attr(dl_url)}">{esc_text(dl_label)}</a>' if (dl_url and dl_label) else ""
        lines.append(f"- <b>{esc_text(it_title)}</b>: {ver_part}{dl_part}")

    if count == 0:
        lines.append("No tool releases recorded yet.")

    lines.extend(["", f"Updated: {utc_now_iso()[:10]} UTC"])
    return "\n".join(lines).strip()


def directory_items_hash(feeds: list[dict[str, Any]], state: dict[str, Any], title: str) -> str:
    """Stable content hash excluding timestamp so unchanged directories skip API edits."""
    dir_items = state.get("directory_items") if isinstance(state.get("directory_items"), dict) else {}
    muted_set = {str(x).strip().lower() for x in (state.get("muted_feeds") or [])}
    rows: list[tuple[str, str, str, str, str, str]] = []
    for feed in feeds:
        if not bool(feed.get("directory", False)):
            continue
        fid = str(feed.get("id") or "").strip()
        if not fid or fid.lower() in muted_set:
            continue
        item = dir_items.get(fid)
        if not isinstance(item, dict) or not item.get("version"):
            continue
        rows.append(
            (
                fid,
                str(item.get("title") or ""),
                str(item.get("version") or ""),
                str(item.get("release_url") or ""),
                str(item.get("download_label") or ""),
                str(item.get("download_url") or ""),
            )
        )
    digest_input = json.dumps({"title": title, "rows": rows}, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(digest_input.encode("utf-8")).hexdigest()[:16]


def _pin_message_quietly(
    bot_token: str,
    chat_id: str,
    message_id: int,
    *,
    poster: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> bool:
    try:
        _telegram_api_post(
            bot_token,
            "pinChatMessage",
            {
                "chat_id": chat_id,
                "message_id": int(message_id),
                "disable_notification": True,
            },
            poster=poster,
        )
        return True
    except Exception as exc:  # noqa: BLE001 - pinning is best-effort if bot lacks pin rights
        print(f"::warning::pinChatMessage failed for {chat_id} msg {message_id}: {exc}", file=sys.stderr)
        return False


def sync_tools_directory(
    *,
    feeds: list[dict[str, Any]],
    state: dict[str, Any],
    defaults: dict[str, Any],
    bot_token: str,
    targets: list[tuple[str, str]],
    repin: bool = False,
    force_edit: bool = False,
    dry_run: bool = False,
    self_repo: str = "",
    poster: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Create, edit in-place, and quietly pin the Latest APK & Tools Directory without unpinning other pins."""
    title = str(defaults.get("directory_title") or "Latest APK & Tools Directory").strip()
    html_text = gh_http._truncate_html_utf16(
        render_tools_directory(feeds, state, title=title, self_repo=self_repo),
        4096,
    )
    cur_hash = directory_items_hash(feeds, state, title)
    dir_topic = str(defaults.get("directory_topic_id") or "").strip()
    dir_targets = apply_feed_topic(targets, dir_topic)

    if dry_run:
        return {"updated": 0, "skipped": 0, "pinned": 0, "changed": False, "preview": html_text, "hash": cur_hash}

    clean_token = str(bot_token or "").strip()
    if not clean_token or not dir_targets:
        return {"updated": 0, "skipped": 0, "pinned": 0, "changed": False, "preview": html_text, "hash": cur_hash}

    dir_msgs = state.setdefault("directory_messages", {})
    updated = 0
    skipped = 0
    pinned = 0
    changed = False
    now_iso = utc_now_iso()

    for chat_id, topic_id in dir_targets:
        key = target_storage_key(chat_id, topic_id)
        prior = dir_msgs.get(key) if isinstance(dir_msgs.get(key), dict) else {}
        existing_mid = prior.get("message_id") if isinstance(prior.get("message_id"), int) else 0
        existing_hash = str(prior.get("hash") or "")

        if existing_mid > 0 and not repin and not force_edit and existing_hash == cur_hash:
            skipped += 1
            continue

        edited_ok = False
        if existing_mid > 0:
            try:
                _telegram_api_post(
                    clean_token,
                    "editMessageText",
                    {
                        "chat_id": chat_id,
                        "message_id": existing_mid,
                        "text": html_text,
                        "parse_mode": "HTML",
                        "link_preview_options": {"is_disabled": True},
                    },
                    poster=poster,
                )
                edited_ok = True
            except Exception as exc:  # noqa: BLE001
                err_low = str(exc).lower()
                if "message is not modified" in err_low:
                    edited_ok = True
                elif any(
                    needle in err_low
                    for needle in (
                        "message to edit not found",
                        "message not found",
                        "message_id_invalid",
                        "message can't be edited",
                    )
                ):
                    edited_ok = False
                else:
                    print(f"::warning::Directory edit failed on {key}: {exc}", file=sys.stderr)
                    continue

            if edited_ok:
                updated += 1
                dir_msgs[key] = {"message_id": existing_mid, "hash": cur_hash, "updated_at": now_iso}
                changed = True
                if repin and _pin_message_quietly(clean_token, chat_id, existing_mid, poster=poster):
                    pinned += 1
                continue

        # Initial creation or auto-recovery when prior pinned message was deleted.
        send_payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": html_text,
            "parse_mode": "HTML",
            "disable_notification": True,
            "link_preview_options": {"is_disabled": True},
        }
        if str(topic_id).isdigit():
            send_payload["message_thread_id"] = int(topic_id)
        try:
            resp = _telegram_api_post(clean_token, "sendMessage", send_payload, poster=poster)
            new_mid = ((resp.get("result") or {}) if isinstance(resp, dict) else {}).get("message_id")
            if isinstance(new_mid, int) and new_mid > 0:
                dir_msgs[key] = {"message_id": new_mid, "hash": cur_hash, "updated_at": now_iso}
                updated += 1
                changed = True
                if _pin_message_quietly(clean_token, chat_id, new_mid, poster=poster):
                    pinned += 1
        except Exception as exc:  # noqa: BLE001
            print(f"::warning::Directory send failed on {key}: {exc}", file=sys.stderr)

    return {"updated": updated, "skipped": skipped, "pinned": pinned, "changed": changed, "preview": html_text, "hash": cur_hash}


def build_admin_action_message(
    updates: list[tuple[str, str, list[str]]],
    *,
    self_repo: str = "",
) -> tuple[str, dict[str, Any]] | None:
    """Build a concise zero-emoji Admin DM with 1-tap build/check buttons for upstream updates."""
    if not updates:
        return None
    lines = ["<b>Upstream Update Detected</b>", ""]
    buttons: list[dict[str, str]] = []
    seen_cb: set[str] = set()
    for idx, (fid, headline, actions) in enumerate(updates):
        if idx < MAX_ADMIN_ALERT_LINES:
            clean_title = sanitize_public_text(headline, self_repo) or fid
            lines.append(f"- <code>{esc_text(fid)}</code>: {esc_text(clean_title)}")
        for act in actions:
            spec = ADMIN_BUILD_ACTION_BUTTONS.get(str(act or "").strip())
            if not spec:
                continue
            label, cb = spec
            if cb in seen_cb:
                continue
            seen_cb.add(cb)
            buttons.append({"text": label, "callback_data": cb})
    if len(updates) > MAX_ADMIN_ALERT_LINES:
        lines.append(f"... and {len(updates) - MAX_ADMIN_ALERT_LINES} more")

    if not buttons:
        return None
    trimmed = buttons[:6]
    keyboard = [trimmed[i : i + 2] for i in range(0, len(trimmed), 2)]
    return gh_http._truncate_html_utf16("\n".join(lines).strip(), 4096), {"inline_keyboard": keyboard}


def _send_admin_dm_html(
    bot_token: str,
    admin_chat_id: str,
    text: str,
    *,
    reply_markup: dict[str, Any] | None = None,
    poster: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> int:
    clean_token = str(bot_token or "").strip()
    admin_targets = gh_http.parse_telegram_targets(str(admin_chat_id or "").strip(), "")
    safe_text = gh_http._truncate_html_utf16(str(text or "").strip(), 4096)
    if not clean_token or not admin_targets or not safe_text:
        return 0
    sent = 0
    for chat_id, topic_id in admin_targets:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": safe_text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if str(topic_id).isdigit():
            payload["message_thread_id"] = int(topic_id)
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        try:
            _telegram_api_post(clean_token, "sendMessage", payload, poster=poster)
            sent += 1
        except Exception as exc:  # noqa: BLE001 - admin alerts are best-effort
            print(f"::warning::Admin DM failed -> {chat_id}: {exc}", file=sys.stderr)
    return sent
