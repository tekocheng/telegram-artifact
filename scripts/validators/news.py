"""Validation checks for config/news-feeds.json and news-feed workflow wiring."""

from __future__ import annotations

import re
from pathlib import Path

from validators.common import DEFAULT_ROOT, ValidationError, read_json, require

try:
    from news.common import ADMIN_BUILD_ACTION_BUTTONS
except ImportError:  # package import (scripts.validators.*)
    from ..news.common import ADMIN_BUILD_ACTION_BUTTONS

VALID_FORMAT_STYLES = frozenset({"kernel_org"})


def validate_news_feeds(news_feeds_path: Path | None = None, *, root: Path | None = None) -> None:
    """Validate config/news-feeds.json and .github/workflows/news-feed.yml when present."""
    base = root or DEFAULT_ROOT
    _read_json = lambda p: read_json(p, base)
    path = news_feeds_path or (base / "config" / "news-feeds.json")
    doc = _read_json(path)
    defaults = doc.get("defaults")
    if defaults is not None:
        require(isinstance(defaults, dict), "config/news-feeds.json defaults must be a JSON object")
        if "max_posts_per_run" in defaults:
            mp = defaults["max_posts_per_run"]
            require(
                isinstance(mp, int) and not isinstance(mp, bool) and mp > 0,
                "config/news-feeds.json defaults.max_posts_per_run must be a positive integer",
            )
        if "auto_directory" in defaults:
            require(
                isinstance(defaults["auto_directory"], bool),
                "config/news-feeds.json defaults.auto_directory must be a boolean",
            )
        if "directory_title" in defaults:
            dtitle = defaults["directory_title"]
            require(
                isinstance(dtitle, str) and bool(dtitle.strip()),
                "config/news-feeds.json defaults.directory_title must be a non-empty string",
            )
        if "directory_topic_id" in defaults:
            dtop = defaults["directory_topic_id"]
            require(
                isinstance(dtop, str) and (dtop == "" or dtop.isdigit()),
                "config/news-feeds.json defaults.directory_topic_id must be empty or numeric digits",
            )
        if "quiet_hours" in defaults:
            qh = defaults["quiet_hours"]
            require(isinstance(qh, dict), "config/news-feeds.json defaults.quiet_hours must be an object")
            require(isinstance(qh.get("enabled"), bool), "config/news-feeds.json defaults.quiet_hours.enabled must be boolean")
            tz_off = qh.get("tz_offset_hours", 7)
            require(
                isinstance(tz_off, int) and not isinstance(tz_off, bool) and -12 <= tz_off <= 14,
                "config/news-feeds.json defaults.quiet_hours.tz_offset_hours must be integer between -12 and 14",
            )
            for hr_key in ("start_hour", "end_hour"):
                hr = qh.get(hr_key)
                require(
                    isinstance(hr, int) and not isinstance(hr, bool) and 0 <= hr <= 23,
                    f"config/news-feeds.json defaults.quiet_hours.{hr_key} must be integer 0..23",
                )

    feeds = doc.get("feeds")
    require(isinstance(feeds, list) and bool(feeds), "config/news-feeds.json must define a non-empty 'feeds' array")
    seen_ids: set[str] = set()
    tag_re = re.compile(r"^#[A-Za-z0-9_]{1,40}$")
    repo_re = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
    gitlab_repo_re = re.compile(r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+$")

    for idx, entry in enumerate(feeds):
        require(isinstance(entry, dict), f"config/news-feeds.json feeds[{idx}] must be an object")
        fid = entry.get("id")
        require(
            isinstance(fid, str) and bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", fid)),
            f"config/news-feeds.json feeds[{idx}] has invalid id: {fid!r}",
        )
        require(fid not in seen_ids, f"config/news-feeds.json has duplicate feed id '{fid}'")
        seen_ids.add(fid)

        ftype = entry.get("type")
        require(
            ftype in {"github_release", "rss", "github_actions", "gitlab_commits", "github_commits", "asb"},
            f"config/news-feeds.json feed '{fid}' has unsupported type '{ftype}'",
        )
        title = entry.get("title")
        require(isinstance(title, str) and bool(title.strip()), f"config/news-feeds.json feed '{fid}' must define non-empty 'title'")
        enabled = entry.get("enabled")
        require(isinstance(enabled, bool), f"config/news-feeds.json feed '{fid}' must define boolean 'enabled'")

        hashtags = entry.get("hashtags", [])
        require(isinstance(hashtags, list), f"config/news-feeds.json feed '{fid}' hashtags must be a list")
        for tag in hashtags:
            require(
                isinstance(tag, str) and bool(tag_re.fullmatch(tag)),
                f"config/news-feeds.json feed '{fid}' has invalid hashtag {tag!r}",
            )

        if ftype in {"github_release", "github_actions"}:
            repo = entry.get("repo")
            require(
                isinstance(repo, str) and bool(repo_re.fullmatch(repo)),
                f"config/news-feeds.json feed '{fid}' requires valid owner/repo 'repo'",
            )
        elif ftype == "github_commits":
            repo = entry.get("repo")
            branch = entry.get("branch")
            require(
                isinstance(repo, str) and bool(repo_re.fullmatch(repo)),
                f"config/news-feeds.json feed '{fid}' requires valid owner/repo 'repo'",
            )
            require(
                isinstance(branch, str) and bool(branch.strip()),
                f"config/news-feeds.json feed '{fid}' requires non-empty 'branch'",
            )
        elif ftype == "gitlab_commits":
            repo = entry.get("repo")
            branch = entry.get("branch")
            require(
                isinstance(repo, str) and bool(gitlab_repo_re.fullmatch(repo)),
                f"config/news-feeds.json feed '{fid}' requires valid GitLab path 'repo'",
            )
            require(
                isinstance(branch, str) and bool(branch.strip()),
                f"config/news-feeds.json feed '{fid}' requires non-empty 'branch'",
            )
        elif ftype in {"rss", "asb"}:
            url = entry.get("url")
            require(
                isinstance(url, str) and bool(re.fullmatch(r"https?://\S+", url)),
                f"config/news-feeds.json feed '{fid}' requires valid http(s) 'url'",
            )

        for bool_field in (
            "directory",
            "respect_quiet_hours",
            "group_commits",
            "include_highlights",
            "link_preview_only",
            "include_prerelease",
            "highlight_apk",
        ):
            if bool_field in entry:
                require(
                    isinstance(entry[bool_field], bool),
                    f"config/news-feeds.json feed '{fid}' {bool_field} must be boolean",
                )

        if "format_style" in entry:
            fstyle = entry["format_style"]
            require(
                isinstance(fstyle, str) and fstyle in VALID_FORMAT_STYLES,
                f"config/news-feeds.json feed '{fid}' has unsupported format_style {fstyle!r}",
            )

        if "topic_id" in entry:
            topic_id = entry["topic_id"]
            require(
                isinstance(topic_id, str) and (topic_id == "" or topic_id.isdigit()),
                f"config/news-feeds.json feed '{fid}' topic_id must be empty or numeric digits",
            )

        for regex_field in ("tag_exclude_regex", "tag_include_regex", "apk_regex"):
            if regex_field in entry:
                raw_re = entry[regex_field]
                require(isinstance(raw_re, str), f"config/news-feeds.json feed '{fid}' {regex_field} must be a string")
                try:
                    re.compile(raw_re)
                except re.error as exc:
                    raise ValidationError(
                        f"config/news-feeds.json feed '{fid}' invalid {regex_field}: {exc}"
                    ) from exc

        for int_field in ("max_posts_per_run", "assets_inline_max", "max_commits_per_post", "highlights_max_lines"):
            if int_field in entry:
                val = entry[int_field]
                require(
                    isinstance(val, int) and not isinstance(val, bool) and val > 0,
                    f"config/news-feeds.json feed '{fid}' {int_field} must be a positive integer",
                )

        if "extra_links" in entry:
            elinks = entry["extra_links"]
            require(isinstance(elinks, list), f"config/news-feeds.json feed '{fid}' extra_links must be a list")
            for link_idx, item in enumerate(elinks):
                require(isinstance(item, dict), f"config/news-feeds.json feed '{fid}' extra_links[{link_idx}] must be an object")
                for k in ("label", "text"):
                    require(
                        isinstance(item.get(k), str) and bool(item[k].strip()),
                        f"config/news-feeds.json feed '{fid}' extra_links[{link_idx}] missing '{k}'",
                    )
                require(
                    isinstance(item.get("url"), str) and bool(re.fullmatch(r"https?://\S+", item["url"])),
                    f"config/news-feeds.json feed '{fid}' extra_links[{link_idx}] needs http(s) url",
                )

        for list_field in ("include_keywords", "exclude_keywords", "branches", "workflows", "conclusions"):
            if list_field in entry:
                vals = entry[list_field]
                require(
                    isinstance(vals, list) and all(isinstance(v, str) and bool(v.strip()) for v in vals),
                    f"config/news-feeds.json feed '{fid}' {list_field} must be a list of non-empty strings",
                )

        if "branch_hashtags" in entry:
            bmap = entry["branch_hashtags"]
            require(isinstance(bmap, dict), f"config/news-feeds.json feed '{fid}' branch_hashtags must be an object")
            for br_name, br_tags in bmap.items():
                require(isinstance(br_name, str) and bool(br_name.strip()), f"config/news-feeds.json feed '{fid}' has empty branch_hashtags key")
                require(isinstance(br_tags, list), f"config/news-feeds.json feed '{fid}' branch_hashtags[{br_name}] must be a list")
                for bt in br_tags:
                    require(
                        isinstance(bt, str) and bool(tag_re.fullmatch(bt)),
                        f"config/news-feeds.json feed '{fid}' branch_hashtags[{br_name}] invalid tag {bt!r}",
                    )

        if "admin_build_actions" in entry:
            acts = entry["admin_build_actions"]
            allowed_acts = set(ADMIN_BUILD_ACTION_BUTTONS.keys())
            require(
                isinstance(acts, list) and all(isinstance(a, str) and a in allowed_acts for a in acts),
                f"config/news-feeds.json feed '{fid}' admin_build_actions contains unsupported action",
            )

    news_wf = base / ".github" / "workflows" / "news-feed.yml"
    if news_wf.is_file():
        wf_text = news_wf.read_text(encoding="utf-8")
        require("schedule:" in wf_text, "news-feed.yml must declare schedule trigger")
        require("workflow_dispatch:" in wf_text, "news-feed.yml must declare workflow_dispatch trigger")
        require("scripts/news_feed.py" in wf_text, "news-feed.yml must invoke scripts/news_feed.py")
