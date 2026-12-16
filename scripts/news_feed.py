#!/usr/bin/env python3
"""Automated Telegram News Feed facade re-exporting scripts/news/ modules."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import gh_http  # noqa: E402,F401
from news.common import (  # noqa: E402,F401
    ADMIN_BUILD_ACTION_BUTTONS,
    DEFAULT_USER_AGENT,
    EMOJI_RE,
    IMAGE_EXT_RE,
    MAX_SEEN_IDS,
    MONTH_NAMES,
    RSS_USER_AGENT,
    STATE_MARKER_RE,
    STATE_RELEASE_NAME,
    STATE_RELEASE_TAG,
    STATE_SCHEMA_VERSION,
    VALID_FEED_TYPES,
    VALID_TAG_RE,
    NewsPost,
    _extract_img_from_html,
    _format_hashtags,
    _format_release_tag_display,
    _self_repo_url_patterns,
    _strip_html,
    _xml_local,
    apply_feed_topic,
    esc_attr,
    esc_text,
    format_duration,
    format_iso_date,
    format_long_date,
    human_size,
    is_quiet_hours,
    load_feeds_config,
    parse_datetime_any,
    resolve_telegram_targets,
    safe_url,
    sanitize_public_text,
    sanitize_public_url,
    strip_emojis,
    target_storage_key,
    truncate_plain,
    utc_now_iso,
    utf16_len,
)
from news.delivery import (  # noqa: E402,F401
    _pin_message_quietly,
    _send_admin_dm_html,
    _telegram_api_post,
    build_admin_action_message,
    directory_items_hash,
    render_tools_directory,
    send_news_post,
    sync_tools_directory,
)
from news.sources import (  # noqa: E402,F401
    _fetch_posts_for_feed,
    _matches_actions_filters,
    _parse_kernel_org_table,
    _parse_rss_entries,
    fetch_asb_posts,
    fetch_github_actions_posts,
    fetch_github_commit_posts,
    fetch_github_release_posts,
    fetch_gitlab_commit_posts,
    fetch_rss_posts,
    format_asb_post,
    format_github_actions_post,
    format_github_commit_post,
    format_github_commits_group_post,
    format_github_release_post,
    format_gitlab_commit_post,
    format_rss_post,
)
from news.state import (  # noqa: E402,F401
    FileStateStore,
    GitHubReleaseStateStore,
    StateStore,
    _merge_seen_ids,
    _select_unseen_posts,
    _update_directory_item_from_fetched,
    make_empty_state,
    normalize_state,
    parse_state_body,
    render_state_body,
)
from news.runner import (  # noqa: E402,F401
    _render_step_summary,
    main,
    parse_args,
    run_announce_action,
    run_directory_action,
    run_mute_action,
    run_news_feed,
)

if __name__ == "__main__":
    raise SystemExit(main())
