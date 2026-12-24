from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent.parent

try:
    import gh_http
except ImportError:  # package import (scripts.news.*)
    from .. import gh_http

from .common import (
    NewsPost,
    apply_feed_topic,
    esc_text,
    is_quiet_hours,
    load_feeds_config,
    resolve_telegram_targets,
    sanitize_public_text,
    utc_now_iso,
)
from .state import (
    FileStateStore,
    GitHubReleaseStateStore,
    StateStore,
    _merge_seen_ids,
    _select_unseen_posts,
    _update_directory_item_from_fetched,
    normalize_state,
)
from .sources import (
    _fetch_posts_for_feed,
    format_github_commits_group_post,
)
from .delivery import (
    MAX_ADMIN_ALERT_LINES,
    _send_admin_dm_html,
    build_admin_action_message,
    send_news_post,
    sync_tools_directory,
)


def run_news_feed(
    *,
    config_path: Path,
    state_store: StateStore,
    feed_filter: str = "",
    dry_run: bool = False,
    force_post: bool = False,
    seed_only: bool = False,
    bot_token: str = "",
    targets: list[tuple[str, str]] | None = None,
    admin_chat_id: str = "",
    error_alert_threshold: int = 3,
    github_token: str = "",
    self_repo: str = "",
    global_max_posts: int = 8,
    post_delay: float = 1.0,
    now_utc: dt.datetime | None = None,
    api_getter: Callable[..., bytes | str] | None = None,
    raw_getter: Callable[..., bytes] | None = None,
    tg_poster: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run one complete poll-format-publish cycle across selected news feeds."""
    defaults, feeds = load_feeds_config(config_path)
    default_max_per_run = int(defaults.get("max_posts_per_run") or 2)
    targets = list(targets or [])
    quiet_active = is_quiet_hours(defaults.get("quiet_hours"), now_utc=now_utc)

    selected: list[dict[str, Any]] = []
    clean_filter = str(feed_filter or "").strip()
    for feed in feeds:
        fid = str(feed.get("id") or "").strip()
        if clean_filter and fid != clean_filter:
            continue
        if not bool(feed.get("enabled", True)) and not clean_filter:
            continue
        selected.append(feed)

    if clean_filter and not selected:
        raise ValueError(f"Unknown news feed id '{clean_filter}'")

    if not dry_run and not seed_only and (not str(bot_token or "").strip() or not targets):
        return {
            "action": "poll",
            "skipped_unconfigured": True,
            "checked": 0,
            "active_checked": 0,
            "posted": 0,
            "seeded": 0,
            "failed": 0,
            "rows": [],
            "previews": [],
        }

    all_config_ids = {str(f.get("id") or "").strip() for f in feeds if str(f.get("id") or "").strip()}
    state = state_store.load()
    feeds_state = state.setdefault("feeds", {})
    muted_set = {str(x).strip().lower() for x in (state.get("muted_feeds") or [])}
    active_checked = 0
    total_posted = 0
    total_seeded = 0
    total_failed = 0
    rows: list[dict[str, Any]] = []
    previews: list[dict[str, str]] = []
    error_alerts: list[tuple[str, int, str]] = []
    actionable_updates: list[tuple[str, str, list[str]]] = []
    state_dirty = False

    def _checkpoint_state() -> None:
        nonlocal feeds_state, state_dirty
        if state_dirty and not dry_run:
            pruned = normalize_state(state, active_feed_ids=all_config_ids)
            state.clear()
            state.update(pruned)
            feeds_state = state.setdefault("feeds", {})
            state_store.save(state)
            state_dirty = False

    dir_result: dict[str, Any] = {}
    admin_action_sent = False

    try:
        # Prefetch all active feeds concurrently so slow upstream hosts do not stall later feeds.
        prefetched: dict[str, tuple[list[NewsPost] | None, Exception | None]] = {}
        active_feeds: list[tuple[dict[str, Any], set[str]]] = []
        for feed in selected:
            fid = str(feed["id"])
            if fid.lower() in muted_set and not force_post:
                continue
            prior = feeds_state.get(fid) if isinstance(feeds_state.get(fid), dict) else None
            seen_set = set(prior.get("seen_ids") or []) if prior else set()
            active_feeds.append((feed, seen_set))

        if len(active_feeds) > 1:
            def _fetch_one(item: tuple[dict[str, Any], set[str]]) -> tuple[str, list[NewsPost] | None, BaseException | None]:
                f, s_set = item
                try:
                    return str(f["id"]), _fetch_posts_for_feed(
                        f,
                        s_set,
                        github_token=github_token,
                        api_getter=api_getter,
                        raw_getter=raw_getter,
                        self_repo=self_repo,
                    ), None
                except BaseException as exc:  # noqa: BLE001 - defer raising until feed's turn in sequential loop
                    return str(f["id"]), None, exc

            with ThreadPoolExecutor(max_workers=min(6, len(active_feeds))) as pool:
                for fid_res, posts_res, err_res in pool.map(_fetch_one, active_feeds):
                    prefetched[fid_res] = (posts_res, err_res)

        for feed in selected:
            fid = str(feed["id"])
            if fid.lower() in muted_set and not force_post:
                rows.append({"id": fid, "status": "muted", "posted": 0, "fetched": 0})
                continue
            active_checked += 1

            prior = feeds_state.get(fid) if isinstance(feeds_state.get(fid), dict) else None
            is_cold_start = (prior is None) or (not bool(prior.get("seeded", True)))
            seen_list = list(prior.get("seen_ids") or []) if prior else []
            seen_set = set(seen_list)
            per_feed_cap = int(feed.get("max_posts_per_run") or default_max_per_run)

            try:
                if fid in prefetched:
                    posts_res, err_res = prefetched[fid]
                    if err_res is not None:
                        raise err_res
                    fetched = posts_res or []
                else:
                    fetched = _fetch_posts_for_feed(
                        feed,
                        seen_set,
                        github_token=github_token,
                        api_getter=api_getter,
                        raw_getter=raw_getter,
                        self_repo=self_repo,
                    )
            except Exception as exc:  # noqa: BLE001 - isolate feed failure so others still run
                total_failed += 1
                err_msg = str(exc)[:240]
                rows.append({"id": fid, "status": "error", "posted": 0, "error": err_msg})
                if not dry_run:
                    entry = (
                        dict(prior)
                        if prior
                        else {"seen_ids": [], "last_id": "", "last_title": "", "last_posted_at": "", "seeded": False}
                    )
                    if prior is None:
                        entry["seeded"] = False
                    prev_errs = int(entry.get("consecutive_errors") or 0)
                    new_errs = prev_errs + 1
                    prev_alerted = bool(entry.get("error_alerted", False))
                    should_alert = (new_errs >= max(1, int(error_alert_threshold))) and not prev_alerted
                    if should_alert:
                        error_alerts.append((fid, new_errs, err_msg))
                    entry["last_checked_at"] = utc_now_iso()
                    entry["last_error"] = err_msg
                    entry["consecutive_errors"] = new_errs
                    entry["error_alerted"] = prev_alerted or should_alert
                    feeds_state[fid] = entry
                    state_dirty = True
                continue

            if _update_directory_item_from_fetched(state, feed, fetched) and not dry_run:
                state_dirty = True

            all_ids = [p.item_id for p in fetched]
            ftype = str(feed.get("type") or "").strip()
            unseen = _select_unseen_posts(
                ftype,
                fetched,
                seen_set,
                format_style=str(feed.get("format_style") or ""),
            )
            now_iso = utc_now_iso()

            if seed_only or (is_cold_start and not force_post):
                action_label = "seed-only" if seed_only else "cold-start seeded"
                total_seeded += 1
                if fetched:
                    previews.append({"id": fid, "item_id": fetched[0].item_id, "text": fetched[0].text, "mode": action_label})
                rows.append({"id": fid, "status": action_label, "posted": 0, "fetched": len(fetched)})
                if not dry_run:
                    feeds_state[fid] = {
                        "seen_ids": _merge_seen_ids(seen_list, all_ids),
                        "last_id": fetched[0].item_id if fetched else (prior.get("last_id", "") if prior else ""),
                        "last_title": fetched[0].title if fetched else (prior.get("last_title", "") if prior else ""),
                        "last_posted_at": prior.get("last_posted_at", "") if prior else "",
                        "last_checked_at": now_iso,
                        "last_error": "",
                        "consecutive_errors": 0,
                        "error_alerted": False,
                        "seeded": True,
                    }
                    state_dirty = True
                continue

            if force_post:
                candidates = [fetched[0]] if fetched else []
                overflow_ids = all_ids[1:]
            else:
                remaining_global = max(0, global_max_posts - total_posted)
                cap = min(per_feed_cap, remaining_global)
                if ftype == "github_commits" and bool(feed.get("group_commits", True)) and len(unseen) > 1:
                    if cap > 0:
                        grouped = format_github_commits_group_post(
                            feed,
                            unseen,
                            prev_item_id=str(prior.get("last_id") or "") if prior else "",
                            maybe_more=(len(unseen) == len(fetched) and len(fetched) >= 15),
                            self_repo=self_repo,
                        )
                        candidates = [grouped]
                        overflow_ids = [p.item_id for p in unseen[1:]]
                    else:
                        # Global post cap reached by earlier feeds: defer unseen items to the next poll.
                        candidates = []
                        overflow_ids = []
                elif cap == 0 and unseen:
                    # Global post cap reached by earlier feeds: defer unseen items to the next poll.
                    candidates = []
                    overflow_ids = []
                else:
                    # Publish oldest items within per_feed_cap first so newer items deferred by
                    # remaining_global stay unseen and are delivered on the next poll.
                    capped = unseen[:per_feed_cap]
                    candidates = list(reversed(capped))[:cap]
                    overflow_ids = [p.item_id for p in unseen[per_feed_cap:]] if len(unseen) > per_feed_cap else []

            if not candidates:
                status = "cap-reached" if unseen else "up-to-date"
                rows.append({"id": fid, "status": status, "posted": 0, "fetched": len(fetched)})
                if not dry_run:
                    if unseen:
                        # Deferred due to global post cap: preserve prior seen_ids and last_id so items post next poll.
                        feeds_state[fid] = {
                            "seen_ids": seen_list,
                            "last_id": prior.get("last_id", "") if prior else "",
                            "last_title": prior.get("last_title", "") if prior else "",
                            "last_posted_at": prior.get("last_posted_at", "") if prior else "",
                            "last_checked_at": now_iso,
                            "last_error": "",
                            "consecutive_errors": 0,
                            "error_alerted": False,
                            "seeded": True,
                        }
                    else:
                        feeds_state[fid] = {
                            "seen_ids": _merge_seen_ids(seen_list, overflow_ids),
                            "last_id": fetched[0].item_id if fetched else (prior.get("last_id", "") if prior else ""),
                            "last_title": fetched[0].title if fetched else (prior.get("last_title", "") if prior else ""),
                            "last_posted_at": prior.get("last_posted_at", "") if prior else "",
                            "last_checked_at": now_iso,
                            "last_error": "",
                            "consecutive_errors": 0,
                            "error_alerted": False,
                            "seeded": True,
                        }
                    state_dirty = True
                continue

            use_quiet = quiet_active and bool(feed.get("respect_quiet_hours", False)) and not force_post
            for post in candidates:
                if use_quiet:
                    post.silent = True

            if dry_run:
                for post in candidates:
                    mode = "dry-run (silent)" if post.silent else "dry-run"
                    previews.append({"id": fid, "item_id": post.item_id, "text": post.text, "mode": mode})
                rows.append({"id": fid, "status": "dry-run", "posted": len(candidates), "fetched": len(fetched)})
                total_posted += len(candidates)
                continue

            feed_targets = apply_feed_topic(targets, str(feed.get("topic_id") or ""))
            posted_ids: list[str] = []
            last_posted_item: NewsPost | None = None
            for post in candidates:
                if total_posted > 0 and post_delay > 0:
                    time.sleep(min(post_delay, 2.0))
                delivered = send_news_post(
                    bot_token,
                    feed_targets,
                    post,
                    poster=tg_poster,
                    post_delay=post_delay,
                )
                if delivered > 0:
                    posted_ids.append(post.item_id)
                    last_posted_item = post
                    total_posted += 1
                else:
                    # Stop immediately so newer items are not marked seen ahead of a failed older item.
                    break

            feed_err = "" if len(posted_ids) == len(candidates) else f"posted {len(posted_ids)}/{len(candidates)}"
            if feed_err:
                total_failed += 1
                prev_errs = int(prior.get("consecutive_errors") or 0) if prior else 0
                new_errs = prev_errs + 1
                prev_alerted = bool(prior.get("error_alerted", False)) if prior else False
                should_alert = (new_errs >= max(1, int(error_alert_threshold))) and not prev_alerted
                if should_alert:
                    error_alerts.append((fid, new_errs, feed_err))
                err_alerted_state = prev_alerted or should_alert
            else:
                new_errs = 0
                err_alerted_state = False
            row_status = "partial-send" if (posted_ids and feed_err) else ("posted" if posted_ids else "send-failed")
            rows.append(
                {
                    "id": fid,
                    "status": row_status,
                    "posted": len(posted_ids),
                    "fetched": len(fetched),
                    "error": feed_err,
                }
            )
            merged_additions = [*reversed(posted_ids), *overflow_ids] if posted_ids else []
            feeds_state[fid] = {
                "seen_ids": _merge_seen_ids(seen_list, merged_additions),
                "last_id": last_posted_item.item_id if last_posted_item else (prior.get("last_id", "") if prior else ""),
                "last_title": last_posted_item.title if last_posted_item else (prior.get("last_title", "") if prior else ""),
                "last_posted_at": now_iso if posted_ids else (prior.get("last_posted_at", "") if prior else ""),
                "last_checked_at": now_iso,
                "last_error": feed_err,
                "consecutive_errors": new_errs,
                "error_alerted": err_alerted_state,
                "seeded": True,
            }
            state_dirty = True
            if posted_ids:
                _checkpoint_state()
                if not force_post and last_posted_item is not None:
                    raw_actions = feed.get("admin_build_actions")
                    if isinstance(raw_actions, list) and raw_actions:
                        actionable_updates.append(
                            (fid, last_posted_item.title, [str(x).strip() for x in raw_actions if str(x).strip()])
                        )

        if bool(defaults.get("auto_directory", True)) and not dry_run and not seed_only and state.get("directory_items"):
            dir_result = sync_tools_directory(
                feeds=feeds,
                state=state,
                defaults=defaults,
                bot_token=bot_token,
                targets=targets,
                repin=False,
                force_edit=False,
                dry_run=False,
                self_repo=self_repo,
                poster=tg_poster,
            )
            if dir_result.get("changed"):
                state_dirty = True
                _checkpoint_state()

        if not dry_run and not seed_only and str(admin_chat_id or "").strip() and str(bot_token or "").strip():
            if error_alerts:
                alert_lines = ["<b>News Feed Error Alert</b>", ""]
                for efid, ecount, emsg in error_alerts[:MAX_ADMIN_ALERT_LINES]:
                    alert_lines.append(f"- <code>{esc_text(efid)}</code> ({ecount}x): {esc_text(emsg[:120])}")
                if len(error_alerts) > MAX_ADMIN_ALERT_LINES:
                    alert_lines.append(f"... and {len(error_alerts) - MAX_ADMIN_ALERT_LINES} more")
                _send_admin_dm_html(bot_token, admin_chat_id, "\n".join(alert_lines), poster=tg_poster)
            built_action = build_admin_action_message(actionable_updates, self_repo=self_repo)
            if built_action is not None:
                act_text, act_markup = built_action
                admin_action_sent = _send_admin_dm_html(
                    bot_token,
                    admin_chat_id,
                    act_text,
                    reply_markup=act_markup,
                    poster=tg_poster,
                ) > 0
    finally:
        _checkpoint_state()

    return {
        "action": "poll",
        "skipped_unconfigured": False,
        "checked": len(selected),
        "active_checked": active_checked,
        "posted": total_posted,
        "seeded": total_seeded,
        "failed": total_failed,
        "error_alerts": [x[0] for x in error_alerts],
        "admin_action_sent": admin_action_sent,
        "quiet_hours_active": quiet_active,
        "directory": dir_result,
        "rows": rows,
        "previews": previews,
    }


def run_directory_action(
    *,
    config_path: Path,
    state_store: StateStore,
    repin: bool = False,
    dry_run: bool = False,
    bot_token: str = "",
    targets: list[tuple[str, str]] | None = None,
    github_token: str = "",
    self_repo: str = "",
    api_getter: Callable[..., bytes | str] | None = None,
    raw_getter: Callable[..., bytes] | None = None,
    tg_poster: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Refresh directory tool versions without posting feed alerts and sync pinned directory."""
    defaults, feeds = load_feeds_config(config_path)
    targets = list(targets or [])
    if not dry_run and (not str(bot_token or "").strip() or not targets):
        return {"action": "repin-directory" if repin else "refresh-directory", "skipped_unconfigured": True, "checked": 0, "posted": 0, "seeded": 0, "failed": 0, "rows": [], "previews": []}

    state = state_store.load()
    rows: list[dict[str, Any]] = []
    dir_feeds = [f for f in feeds if bool(f.get("enabled", True)) and bool(f.get("directory", False))]
    failed = 0
    for feed in dir_feeds:
        fid = str(feed["id"])
        try:
            fetched = _fetch_posts_for_feed(
                feed,
                set(),
                github_token=github_token,
                api_getter=api_getter,
                raw_getter=raw_getter,
                self_repo=self_repo,
            )
            _update_directory_item_from_fetched(state, feed, fetched)
            rows.append({"id": fid, "status": "refreshed", "posted": 0, "fetched": len(fetched)})
        except Exception as exc:  # noqa: BLE001
            failed += 1
            rows.append({"id": fid, "status": "error", "posted": 0, "error": str(exc)[:240]})

    dir_res = sync_tools_directory(
        feeds=feeds,
        state=state,
        defaults=defaults,
        bot_token=bot_token,
        targets=targets,
        repin=repin,
        force_edit=True,
        dry_run=dry_run,
        self_repo=self_repo,
        poster=tg_poster,
    )
    if not dry_run and targets and int(dir_res.get("updated", 0)) == 0 and int(dir_res.get("skipped", 0)) == 0:
        failed += 1
    if not dry_run and (state.get("directory_items") or dir_res.get("changed")):
        state_store.save(state)

    previews = [{"id": "tools-directory", "item_id": dir_res.get("hash", ""), "text": dir_res.get("preview", ""), "mode": "repin" if repin else "refresh"}]
    return {
        "action": "repin-directory" if repin else "refresh-directory",
        "skipped_unconfigured": False,
        "checked": len(dir_feeds),
        "posted": int(dir_res.get("updated", 0)),
        "seeded": 0,
        "failed": failed,
        "directory": dir_res,
        "rows": rows,
        "previews": previews,
    }


def run_mute_action(
    *,
    config_path: Path,
    state_store: StateStore,
    feed_id: str,
    mute: bool,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Mute or unmute a feed ID inside telegram-news-state."""
    _, feeds = load_feeds_config(config_path)
    clean_id = str(feed_id or "").strip().lower()
    known_ids = {str(f.get("id") or "").strip().lower() for f in feeds}
    if not clean_id or clean_id not in known_ids:
        raise ValueError(f"Unknown news feed id '{feed_id}'")

    state = state_store.load()
    muted = {str(x).strip().lower() for x in (state.get("muted_feeds") or [])}
    if mute:
        muted.add(clean_id)
    else:
        muted.discard(clean_id)
    state["muted_feeds"] = sorted(muted)
    if not dry_run:
        state_store.save(state)
    action_label = "mute" if mute else "unmute"
    return {
        "action": action_label,
        "skipped_unconfigured": False,
        "checked": 1,
        "posted": 0,
        "seeded": 0,
        "failed": 0,
        "muted_feeds": state["muted_feeds"],
        "rows": [{"id": clean_id, "status": "muted" if mute else "unmuted", "posted": 0, "fetched": 0}],
        "previews": [],
    }


def run_announce_action(
    *,
    announce_text: str,
    announce_target: str = "news",
    announce_silent: bool = False,
    dry_run: bool = False,
    bot_token: str = "",
    targets: list[tuple[str, str]] | None = None,
    self_repo: str = "",
    tg_poster: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Sanitize and publish an admin announcement to Telegram channel/news targets."""
    clean_text = sanitize_public_text(announce_text, self_repo)
    if not clean_text:
        raise ValueError("Announcement text is empty after sanitization.")
    html_text = gh_http._truncate_html_utf16(f"<b>Announcement</b>\n\n{esc_text(clean_text)}", 4096)
    post = NewsPost(
        feed_id="announce",
        item_id=f"ann:{announce_target}",
        title="Announcement",
        text=html_text,
        link_preview_options={"is_disabled": True},
        silent=announce_silent,
    )
    if dry_run:
        return {
            "action": "announce",
            "skipped_unconfigured": False,
            "checked": 1,
            "posted": 1,
            "seeded": 0,
            "failed": 0,
            "rows": [{"id": f"announce:{announce_target}", "status": "dry-run", "posted": 1, "fetched": 1}],
            "previews": [{"id": f"announce:{announce_target}", "item_id": "announcement", "text": html_text, "mode": "dry-run"}],
        }
    targets = list(targets or [])
    if not str(bot_token or "").strip() or not targets:
        return {"action": "announce", "skipped_unconfigured": True, "checked": 0, "posted": 0, "seeded": 0, "failed": 0, "rows": [], "previews": []}
    sent = send_news_post(bot_token, targets, post, poster=tg_poster, post_delay=0.5)
    return {
        "action": "announce",
        "skipped_unconfigured": False,
        "checked": 1,
        "posted": sent,
        "seeded": 0,
        "failed": 0 if sent > 0 else 1,
        "rows": [{"id": f"announce:{announce_target}", "status": "posted" if sent > 0 else "send-failed", "posted": sent, "fetched": 1}],
        "previews": [{"id": f"announce:{announce_target}", "item_id": "announcement", "text": html_text, "mode": "posted"}],
    }


def _render_step_summary(result: dict[str, Any]) -> str:
    lines = [f"### Telegram News Feed ({result.get('action', 'poll')})", ""]
    if result.get("skipped_unconfigured"):
        lines.append("Skipped live publish: set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_NEWS_CHAT_ID` (or `TELEGRAM_CHAT_ID`).")
        return "\n".join(lines) + "\n"

    lines.append(
        f"- **Checked feeds**: {result.get('checked', 0)} | "
        f"**Posted**: {result.get('posted', 0)} | "
        f"**Seeded**: {result.get('seeded', 0)} | "
        f"**Errors**: {result.get('failed', 0)}"
    )
    dir_info = result.get("directory") if isinstance(result.get("directory"), dict) else {}
    if dir_info:
        lines.append(
            f"- **Tools Directory**: updated={dir_info.get('updated', 0)}, pinned={dir_info.get('pinned', 0)}, skipped={dir_info.get('skipped', 0)}"
        )
    rows = result.get("rows") or []
    if rows:
        lines.extend(["", "| Feed | Status | Fetched | Posted | Note |", "|---|---|---:|---:|---|"])
        for row in rows:
            note = str(row.get("error") or "-")
            lines.append(
                f"| `{row.get('id')}` | {row.get('status')} | {row.get('fetched', 0)} | {row.get('posted', 0)} | {note} |"
            )

    previews = result.get("previews") or []
    if previews:
        lines.extend(["", "<details><summary>Formatted preview samples</summary>", ""])
        for prev in previews:
            lines.append(f"#### `{prev.get('id')}` (`{prev.get('item_id')}`, {prev.get('mode')})")
            lines.extend(["```html", str(prev.get("text") or ""), "```", ""])
        lines.append("</details>")
    return "\n".join(lines) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Publish Pzqqt-style kernel news to Telegram.")
    parser.add_argument(
        "--action",
        default="poll",
        choices=["poll", "refresh-directory", "repin-directory", "mute", "unmute", "announce"],
        help="Operation mode",
    )
    parser.add_argument("--config", default=str(ROOT / "config" / "news-feeds.json"), help="Path to news-feeds.json")
    parser.add_argument("--feed", default="", help="Optional single feed id to process (required for mute/unmute)")
    parser.add_argument("--dry-run", action="store_true", help="Format and print previews without posting or saving state")
    parser.add_argument("--force-post", action="store_true", help="Re-post latest matching item per selected feed")
    parser.add_argument("--seed-only", action="store_true", help="Seed current upstream items into state without posting")
    parser.add_argument("--announce-target", default="news", choices=["news", "channel"], help="Target for announce action")
    parser.add_argument("--announce-silent", action="store_true", help="Send announcement without notification sound")
    parser.add_argument("--state-file", default="", help="Use local JSON state file instead of GitHub Release state")
    parser.add_argument("--step-summary", default="", help="Optional path to append Markdown summary")
    parser.add_argument("--post-delay", type=float, default=1.0, help="Seconds to sleep between Telegram posts")
    parser.add_argument("--global-max-posts", type=int, default=8, help="Maximum total posts per execution")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config_path = Path(args.config)
    self_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    gh_token = gh_http.env_github_token()

    if args.state_file:
        store: StateStore = FileStateStore(Path(args.state_file))
    else:
        if not self_repo or not gh_token:
            if args.dry_run:
                store = FileStateStore(Path(os.environ.get("RUNNER_TEMP", ".")).joinpath("news-feed-dryrun-state.json"))
            else:
                print("::error::GITHUB_REPOSITORY and GH_TOKEN are required unless --state-file is set.", file=sys.stderr)
                return 1
        else:
            store = GitHubReleaseStateStore(self_repo, gh_token)

    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    news_targets = resolve_telegram_targets(
        news_chat_id=os.environ.get("TELEGRAM_NEWS_CHAT_ID", ""),
        news_topic_id=os.environ.get("TELEGRAM_NEWS_TOPIC_ID", ""),
        fallback_chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""),
        fallback_topic_id=os.environ.get("TELEGRAM_TOPIC_ID", ""),
    )

    try:
        if args.action in {"refresh-directory", "repin-directory"}:
            result = run_directory_action(
                config_path=config_path,
                state_store=store,
                repin=(args.action == "repin-directory"),
                dry_run=args.dry_run,
                bot_token=bot_token,
                targets=news_targets,
                github_token=gh_token,
                self_repo=self_repo,
            )
        elif args.action in {"mute", "unmute"}:
            result = run_mute_action(
                config_path=config_path,
                state_store=store,
                feed_id=args.feed,
                mute=(args.action == "mute"),
                dry_run=args.dry_run,
            )
        elif args.action == "announce":
            ann_targets = (
                resolve_telegram_targets(
                    fallback_chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""),
                    fallback_topic_id=os.environ.get("TELEGRAM_TOPIC_ID", ""),
                )
                if args.announce_target == "channel"
                else news_targets
            )
            result = run_announce_action(
                announce_text=os.environ.get("ANNOUNCE_TEXT", ""),
                announce_target=args.announce_target,
                announce_silent=args.announce_silent,
                dry_run=args.dry_run,
                bot_token=bot_token,
                targets=ann_targets,
                self_repo=self_repo,
            )
        else:
            result = run_news_feed(
                config_path=config_path,
                state_store=store,
                feed_filter=args.feed,
                dry_run=args.dry_run,
                force_post=args.force_post,
                seed_only=args.seed_only,
                bot_token=bot_token,
                targets=news_targets,
                admin_chat_id=os.environ.get("TELEGRAM_ADMIN_CHAT_ID", ""),
                github_token=gh_token,
                self_repo=self_repo,
                global_max_posts=args.global_max_posts,
                post_delay=args.post_delay,
            )
    except ValueError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1

    if args.step_summary:
        summary_path = Path(args.step_summary)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        with summary_path.open("a", encoding="utf-8") as fh:
            fh.write(_render_step_summary(result))

    if result.get("skipped_unconfigured"):
        print("Telegram News Feed skipped: TELEGRAM_BOT_TOKEN or target chat ID is unset.")
        return 0

    for prev in result.get("previews") or []:
        if args.dry_run:
            print(f"\n--- PREVIEW [{prev['id']}] ({prev['item_id']}) ---\n{prev['text']}\n")

    print(
        f"News feed finished: action={result.get('action', 'poll')} checked={result['checked']} "
        f"posted={result['posted']} seeded={result['seeded']} failed={result['failed']}"
    )
    effective_checked = int(result.get("active_checked", result["checked"]))
    if effective_checked > 0 and result["failed"] >= effective_checked:
        print("::error::All selected news feeds failed.", file=sys.stderr)
        return 1
    return 0
