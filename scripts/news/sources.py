from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable

try:
    import gh_http
except ImportError:  # package import (scripts.news.*)
    from .. import gh_http

from .common import (
    DEFAULT_USER_AGENT,
    IMAGE_EXT_RE,
    MAX_SEEN_IDS,
    MONTH_NAMES,
    NewsPost,
    RSS_USER_AGENT,
    _extract_img_from_html,
    _format_hashtags,
    _format_release_tag_display,
    _strip_html,
    _xml_local,
    esc_attr,
    esc_text,
    format_duration,
    format_iso_date,
    format_long_date,
    human_size,
    parse_datetime_any,
    safe_url,
    sanitize_public_text,
    sanitize_public_url,
    truncate_plain,
    utc_now_iso,
    utf16_len,
)

_EPOCH_UTC = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)


def _extract_release_highlights(body: str, *, max_lines: int = 6, self_repo: str = "") -> list[str]:
    """Extract clean, emoji-free bullet highlights from a GitHub release Markdown body."""
    limit = max(1, int(max_lines))
    items: list[str] = []
    seen: set[str] = set()
    for raw_line in str(body or "").splitlines():
        m = re.match(r"^\s*[-*]\s+(.+?)\s*$", raw_line)
        if not m:
            continue
        text = m.group(1)
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
        text = text.replace("`", "").replace("**", "").replace("__", "")
        text = sanitize_public_text(text, self_repo)
        text = re.sub(r"\s+", " ", text).strip(" -:\t")
        if not text or re.match(r"^full changelog\b", text, re.I):
            continue
        short = truncate_plain(text, 140)
        low = short.lower()
        if low in seen:
            continue
        seen.add(low)
        items.append(short)
        if len(items) >= limit:
            break
    return items


def format_github_release_post(feed: dict[str, Any], rel: dict[str, Any], *, self_repo: str = "") -> NewsPost | None:
    """Format a GitHub release object matching Pzqqt's release announcement layout."""
    tag_name = str(rel.get("tag_name") or "").strip()
    if not tag_name:
        return None
    repo = str(feed.get("repo") or "").strip()
    title = sanitize_public_text(str(feed.get("title") or repo), self_repo)
    date_str = format_iso_date(rel.get("published_at") or rel.get("created_at"))
    hashtags = _format_hashtags(feed.get("hashtags"), self_repo)
    html_url = sanitize_public_url(rel.get("html_url"), self_repo)
    if not html_url and repo:
        html_url = sanitize_public_url(f"https://github.com/{repo}/releases/tag/{urllib.parse.quote(tag_name, safe='')}", self_repo)

    display_tag = sanitize_public_text(_format_release_tag_display(tag_name, feed), self_repo)

    lines: list[str] = [f"<b>{esc_text(title)}</b>", esc_text(date_str)]
    if hashtags:
        lines.append(esc_text(hashtags))

    lines.append("")
    lines.append("Release tag:")
    if html_url:
        lines.append(f'<a href="{esc_attr(html_url)}">{esc_text(display_tag)}</a>')
    else:
        lines.append(esc_text(display_tag))

    if bool(feed.get("include_highlights", False)):
        highlights = _extract_release_highlights(
            str(rel.get("body") or ""),
            max_lines=int(feed.get("highlights_max_lines") or 6),
            self_repo=self_repo,
        )
        if highlights:
            lines.append("")
            lines.append("Highlights:")
            for item in highlights:
                lines.append(f"- {esc_text(item)}")

    raw_assets = rel.get("assets") if isinstance(rel.get("assets"), list) else []
    assets = [a for a in raw_assets if isinstance(a, dict) and str(a.get("name") or "").strip()]
    highlight_apk = bool(feed.get("highlight_apk", False))
    inline_max = int(feed.get("assets_inline_max") or 5)

    apk_candidates = [a for a in assets if str(a.get("name") or "").strip().lower().endswith(".apk")]
    apk_regex = str(feed.get("apk_regex") or "").strip()
    selected_apks = apk_candidates
    if apk_regex and apk_candidates:
        filtered = [a for a in apk_candidates if re.search(apk_regex, str(a.get("name") or ""))]
        if filtered:
            selected_apks = filtered
    selected_apks = selected_apks[:4]

    if highlight_apk:
        regular_assets = [a for a in assets if not str(a.get("name") or "").strip().lower().endswith(".apk")]
    else:
        regular_assets = assets

    if len(assets) > inline_max:
        lines.append("")
        lines.append("Assets:")
        if html_url:
            lines.append(f'There are too many, see <a href="{esc_attr(html_url)}">here</a>')
        else:
            lines.append("There are too many")
    elif regular_assets:
        lines.append("")
        lines.append("Assets:")
        for asset in regular_assets:
            aname = sanitize_public_text(str(asset.get("name") or "").strip(), self_repo)
            aurl = sanitize_public_url(asset.get("browser_download_url"), self_repo)
            asize = human_size(asset.get("size"))
            suffix = f" ({asize})" if asize else ""
            if aurl:
                lines.append(f'<a href="{esc_attr(aurl)}">{esc_text(aname)}</a>{esc_text(suffix)}')
            else:
                lines.append(esc_text(f"{aname}{suffix}"))

    if highlight_apk and selected_apks:
        lines.append("")
        lines.append("Download apk:")
        for asset in selected_apks:
            aname = sanitize_public_text(str(asset.get("name") or "").strip(), self_repo)
            aurl = sanitize_public_url(asset.get("browser_download_url"), self_repo)
            asize = human_size(asset.get("size"))
            suffix = f" ({asize})" if asize else ""
            if aurl:
                lines.append(f'<a href="{esc_attr(aurl)}">{esc_text(aname)}</a>{esc_text(suffix)}')
            else:
                lines.append(esc_text(f"{aname}{suffix}"))

    extra_links = feed.get("extra_links") if isinstance(feed.get("extra_links"), list) else []
    first_extra_dl: tuple[str, str] | None = None
    for extra in extra_links:
        if not isinstance(extra, dict):
            continue
        elabel = sanitize_public_text(str(extra.get("label") or "").strip(), self_repo)
        etext = sanitize_public_text(str(extra.get("text") or "Here").strip(), self_repo)
        eurl = sanitize_public_url(extra.get("url"), self_repo)
        if elabel and eurl:
            if first_extra_dl is None:
                first_extra_dl = (elabel, eurl)
            lines.append("")
            lines.append(f"{esc_text(elabel)}:")
            lines.append(f'<a href="{esc_attr(eurl)}">{esc_text(etext)}</a>')

    dir_item: dict[str, str] | None = None
    if bool(feed.get("directory", False)):
        dir_title = re.sub(r"\s+Update$", "", title).strip() or title
        dl_label = ""
        dl_url = ""
        if highlight_apk and selected_apks:
            preferred_apk = next(
                (
                    a
                    for a in selected_apks
                    if not any(tok in str(a.get("name") or "").lower() for tok in ("debug", "spoofed"))
                ),
                selected_apks[0],
            )
            dl_url = sanitize_public_url(preferred_apk.get("browser_download_url"), self_repo)
            sz = human_size(preferred_apk.get("size"))
            dl_label = f"APK ({sz})" if sz else "APK"
        elif first_extra_dl is not None and len(assets) > inline_max:
            dl_label, dl_url = first_extra_dl
        elif regular_assets and len(assets) <= inline_max:
            preferred_asset = next(
                (
                    a
                    for a in regular_assets
                    if not any(tok in str(a.get("name") or "").lower() for tok in ("debug", "symbols", "src"))
                ),
                regular_assets[0],
            )
            dl_url = sanitize_public_url(preferred_asset.get("browser_download_url"), self_repo)
            aname_low = str(preferred_asset.get("name") or "").lower()
            ext = "APK" if aname_low.endswith(".apk") else ("ZIP" if aname_low.endswith(".zip") else "Download")
            sz = human_size(preferred_asset.get("size"))
            dl_label = f"{ext} ({sz})" if sz else ext
        elif first_extra_dl is not None:
            dl_label, dl_url = first_extra_dl

        dir_item = {
            "title": dir_title,
            "version": display_tag,
            "release_url": html_url,
            "download_label": dl_label,
            "download_url": dl_url,
            "date": date_str,
        }

    preview = {"is_disabled": False, "url": html_url, "prefer_large_media": True} if html_url else {"is_disabled": True}
    return NewsPost(
        feed_id=str(feed["id"]),
        item_id=f"rel:{tag_name}",
        title=f"{title} ({display_tag})",
        text="\n".join(lines).strip(),
        item_url=html_url,
        link_preview_options=preview,
        directory_item=dir_item,
    )


def fetch_github_release_posts(
    feed: dict[str, Any],
    *,
    github_token: str = "",
    getter: Callable[..., bytes | str] | None = None,
    self_repo: str = "",
) -> list[NewsPost]:
    """Fetch and filter GitHub Releases (newest first)."""
    repo = str(feed.get("repo") or "").strip()
    url = f"https://api.github.com/repos/{repo}/releases?per_page=25"
    payload = gh_http.http_get_json(
        url,
        token=github_token,
        timeout=25,
        retries=3,
        user_agent=DEFAULT_USER_AGENT,
        getter=getter,
    )
    if not isinstance(payload, list):
        raise ValueError(f"Unexpected GitHub releases payload for {repo}")

    include_pre = bool(feed.get("include_prerelease", False))
    excl_re_str = str(feed.get("tag_exclude_regex") or "").strip()
    incl_re_str = str(feed.get("tag_include_regex") or "").strip()
    excl_re = re.compile(excl_re_str) if excl_re_str else None
    incl_re = re.compile(incl_re_str) if incl_re_str else None

    releases = [rel for rel in payload if isinstance(rel, dict)]
    releases.sort(
        key=lambda r: parse_datetime_any(r.get("published_at") or r.get("created_at")) or _EPOCH_UTC,
        reverse=True,
    )

    posts: list[NewsPost] = []
    for rel in releases:
        if rel.get("draft"):
            continue
        if rel.get("prerelease") and not include_pre:
            continue
        tag_name = str(rel.get("tag_name") or "").strip()
        if not tag_name:
            continue
        if excl_re and excl_re.search(tag_name):
            continue
        if incl_re and not incl_re.search(tag_name):
            continue
        post = format_github_release_post(feed, rel, self_repo=self_repo)
        if post is not None:
            posts.append(post)
    return posts


def _parse_kernel_org_table(raw_html: str) -> dict[str, tuple[str, str]]:
    """Extract Version, Released, Source, and ChangeLog from kernel.org RSS HTML table."""
    unescaped = html.unescape(str(raw_html or ""))
    extracted: dict[str, tuple[str, str]] = {}
    for row_html in re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", unescaped):
        th_m = re.search(r"(?is)<th[^>]*>(.*?)</th>", row_html)
        td_m = re.search(r"(?is)<td[^>]*>(.*?)</td>", row_html)
        if not th_m or not td_m:
            continue
        key = _strip_html(th_m.group(1)).rstrip(":").strip().lower()
        td_inner = td_m.group(1)
        val_text = _strip_html(td_inner)
        link_m = re.search(r"""<a[^>]+href=["']([^"']+)["'][^>]*>(.*?)</a>""", td_inner, re.I | re.S)
        href = safe_url(link_m.group(1)) if link_m else ""
        link_label = _strip_html(link_m.group(2)) if link_m else val_text
        extracted[key] = (link_label or val_text, href)
    return extracted


def _parse_rss_entries(raw_xml: bytes) -> list[dict[str, Any]]:
    """Parse both RSS 2.0 <item> and Atom 1.0 <entry> elements into uniform dicts."""
    stripped = raw_xml.lstrip(b"\xef\xbb\xbf \t\r\n")
    root = ET.fromstring(stripped)
    entries: list[dict[str, Any]] = []
    root_name = _xml_local(root.tag)

    nodes: list[ET.Element]
    if root_name == "feed":
        nodes = [child for child in root if _xml_local(child.tag) == "entry"]
    else:
        channel = next((child for child in root if _xml_local(child.tag) == "channel"), root)
        nodes = [child for child in channel if _xml_local(child.tag) == "item"]

    for node in nodes:
        title = ""
        link = ""
        guid = ""
        pub_raw = ""
        desc_raw = ""
        content_raw = ""
        categories: list[str] = []
        image_url = ""

        for child in node:
            lname = _xml_local(child.tag)
            text = (child.text or "").strip()
            if lname == "title" and not title:
                title = "".join(child.itertext()).strip()
            elif lname == "guid" and not guid:
                guid = text
            elif lname == "id" and not guid:
                guid = text
            elif lname in {"pubdate", "published", "updated", "date"} and not pub_raw:
                pub_raw = text
            elif lname in {"description", "summary"} and not desc_raw:
                desc_raw = "".join(child.itertext()).strip() if list(child) else text
            elif lname in {"encoded", "content"}:
                chunk = "".join(child.itertext()).strip() if list(child) else text
                if chunk and len(chunk) > len(content_raw):
                    content_raw = chunk
                href = safe_url(child.attrib.get("url"))
                medium = str(child.attrib.get("medium") or "").lower()
                ctype = str(child.attrib.get("type") or "").lower()
                if href and not image_url and (medium == "image" or ctype.startswith("image/") or IMAGE_EXT_RE.search(href)):
                    image_url = href
            elif lname == "category":
                cat = text or str(child.attrib.get("term") or "").strip()
                if cat:
                    categories.append(cat)
            elif lname == "link":
                href = safe_url(child.attrib.get("href"))
                rel_attr = str(child.attrib.get("rel") or "alternate").lower()
                if href and (rel_attr == "alternate" or not link):
                    link = href
                elif text and not link:
                    link = safe_url(text)
            elif lname == "enclosure":
                href = safe_url(child.attrib.get("url"))
                ctype = str(child.attrib.get("type") or "").lower()
                if href and not image_url and (ctype.startswith("image/") or IMAGE_EXT_RE.search(href)):
                    image_url = href
            elif lname == "thumbnail":
                href = safe_url(child.attrib.get("url"))
                if href and not image_url and IMAGE_EXT_RE.search(href):
                    image_url = href

        raw_body = content_raw or desc_raw
        if not image_url:
            image_url = _extract_img_from_html(raw_body)

        item_id = guid or link or hashlib.sha256(title.encode("utf-8")).hexdigest()[:16]
        entries.append(
            {
                "id": item_id,
                "title": _strip_html(title) or title,
                "link": link,
                "pub_raw": pub_raw,
                "desc_raw": raw_body or desc_raw,
                "summary": _strip_html(raw_body or desc_raw),
                "categories": categories,
                "image_url": image_url,
            }
        )
    return entries


def format_rss_post(feed: dict[str, Any], entry: dict[str, Any], *, self_repo: str = "") -> NewsPost | None:
    """Format an RSS/Atom item either in standard Phoronix style or kernel.org table style."""
    title = sanitize_public_text(entry.get("title", ""), self_repo)
    if not title:
        return None
    link = sanitize_public_url(entry.get("link", ""), self_repo)
    hashtags = _format_hashtags(feed.get("hashtags"), self_repo)
    desc_raw = str(entry.get("desc_raw") or "")
    format_style = str(feed.get("format_style") or "").strip().lower()

    if format_style == "kernel_org":
        table = _parse_kernel_org_table(desc_raw)
        version_text, _ = table.get("version", (title, ""))
        released_text, _ = table.get("released", ("", ""))
        source_text, source_url = table.get("source", ("", ""))
        changelog_text, changelog_url = table.get("changelog", ("", ""))

        clean_version = sanitize_public_text(version_text or title, self_repo)
        date_line = sanitize_public_text(released_text, self_repo) or format_iso_date(entry.get("pub_raw"))
        header_title = sanitize_public_text(str(feed.get("title") or "Linux Kernel Update"), self_repo)

        lines: list[str] = [f"<b>{esc_text(header_title)}</b>", esc_text(date_line)]
        if hashtags:
            lines.append(esc_text(hashtags))
        lines.append("")
        lines.append(f"Release:\n{esc_text(clean_version)}")

        safe_src = sanitize_public_url(source_url, self_repo)
        if safe_src:
            lines.append("")
            lines.append(f'Source:\n<a href="{esc_attr(safe_src)}">{esc_text(sanitize_public_text(source_text, self_repo))}</a>')

        safe_cl = sanitize_public_url(changelog_url, self_repo)
        if safe_cl:
            lines.append("")
            lines.append(f'ChangeLog:\n<a href="{esc_attr(safe_cl)}">{esc_text(sanitize_public_text(changelog_text, self_repo))}</a>')

        return NewsPost(
            feed_id=str(feed["id"]),
            item_id=f"rss:{entry['id']}",
            title=f"{header_title} ({clean_version})",
            text="\n".join(lines).strip(),
            item_url=safe_cl or safe_src or link,
            link_preview_options={"is_disabled": True},
        )

    long_date = format_long_date(entry.get("pub_raw"))
    subtitle_raw = str(feed.get("subtitle") or "").strip()
    if not subtitle_raw and isinstance(entry.get("categories"), list) and entry["categories"]:
        subtitle_raw = str(entry["categories"][0]).strip()
    subtitle = sanitize_public_text(subtitle_raw, self_repo)
    raw_summary = sanitize_public_text(entry.get("summary", ""), self_repo)
    link_preview_only = bool(feed.get("link_preview_only", False))
    photo_url = "" if link_preview_only else sanitize_public_url(entry.get("image_url", ""), self_repo)

    def _build_rss_html(summary_limit: int) -> str:
        header = f'<b><a href="{esc_attr(link)}">{esc_text(title)}</a></b>' if link else f"<b>{esc_text(title)}</b>"
        meta = f"{esc_text(long_date)} - <i>{esc_text(subtitle)}</i>" if subtitle else esc_text(long_date)
        parts = [f"{header}\n{meta}"]
        summary_txt = truncate_plain(raw_summary, summary_limit) if raw_summary else ""
        if summary_txt:
            parts.append(esc_text(summary_txt))
        if hashtags:
            parts.append(esc_text(hashtags))
        return "\n\n".join(parts).strip()

    text = _build_rss_html(360)
    if photo_url and utf16_len(text) > 1024:
        # Shrink summary once so Telegram sendPhoto captions never exceed 1024 code units.
        for candidate_limit in (240, 140, 60):
            candidate = _build_rss_html(candidate_limit)
            if utf16_len(candidate) <= 1024:
                text = candidate
                break
        if utf16_len(text) > 1024:
            photo_url = ""
            text = _build_rss_html(360)

    if not link:
        preview = {"is_disabled": True}
    elif link_preview_only:
        preview = {"is_disabled": False, "url": link, "prefer_small_media": True, "show_above_text": False}
    else:
        preview = {"is_disabled": False, "url": link, "prefer_large_media": True, "show_above_text": True}
    return NewsPost(
        feed_id=str(feed["id"]),
        item_id=f"rss:{entry['id']}",
        title=title,
        text=text,
        item_url=link,
        photo_url=photo_url,
        link_preview_options=preview,
    )


def fetch_rss_posts(
    feed: dict[str, Any],
    *,
    raw_getter: Callable[..., bytes] | None = None,
    self_repo: str = "",
) -> list[NewsPost]:
    """Fetch an RSS/Atom XML feed and apply include/exclude keyword filters."""
    url = safe_url(feed.get("url"))
    if not url:
        raise ValueError(f"RSS feed '{feed.get('id')}' has invalid url")
    req_headers = {
        "User-Agent": RSS_USER_AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9",
    }
    if raw_getter is not None:
        raw_bytes = raw_getter(url, headers=req_headers)
    else:
        raw_bytes = gh_http.http_get_bytes(url, headers=req_headers, timeout=25, retries=3, user_agent=RSS_USER_AGENT)

    entries = _parse_rss_entries(raw_bytes)
    include_kws = [str(k).lower() for k in (feed.get("include_keywords") or []) if bool(str(k).strip())]
    exclude_kws = [str(k).lower() for k in (feed.get("exclude_keywords") or []) if bool(str(k).strip())]

    posts: list[NewsPost] = []
    for entry in entries:
        haystack = " ".join(
            [
                str(entry.get("title") or ""),
                str(entry.get("summary") or ""),
                " ".join(str(c) for c in (entry.get("categories") or [])),
            ]
        ).lower()
        if include_kws and not any(kw in haystack for kw in include_kws):
            continue
        if exclude_kws and any(kw in haystack for kw in exclude_kws):
            continue
        post = format_rss_post(feed, entry, self_repo=self_repo)
        if post is not None:
            posts.append(post)
    return posts[:MAX_SEEN_IDS]


def _matches_actions_filters(run: dict[str, Any], feed: dict[str, Any]) -> bool:
    conclusions = [str(c).strip().lower() for c in (feed.get("conclusions") or ["success"]) if str(c).strip()]
    conclusion = str(run.get("conclusion") or "").strip().lower()
    if conclusions and conclusion not in conclusions:
        return False

    branches = [str(b).strip() for b in (feed.get("branches") or []) if str(b).strip()]
    head_branch = str(run.get("head_branch") or "").strip()
    if branches and head_branch not in branches:
        return False

    workflows = [str(w).strip() for w in (feed.get("workflows") or []) if str(w).strip()]
    if workflows:
        wf_path = str(run.get("path") or "").strip()
        wf_name = str(run.get("name") or "").strip()
        if wf_path not in workflows and wf_name not in workflows:
            return False

    return True


def format_github_actions_post(
    feed: dict[str, Any],
    run: dict[str, Any],
    artifacts: list[dict[str, Any]],
    *,
    self_repo: str = "",
) -> NewsPost | None:
    """Format a completed GitHub Actions run matching Pzqqt's CI tracker layout."""
    run_id = run.get("id")
    if not isinstance(run_id, int):
        return None
    repo = str(feed.get("repo") or "").strip()
    repo_name = repo.split("/", 1)[-1] if "/" in repo else repo
    head_branch = str(run.get("head_branch") or "").strip()

    branch_hashtags = feed.get("branch_hashtags") if isinstance(feed.get("branch_hashtags"), dict) else {}
    tags_raw = branch_hashtags.get(head_branch) if head_branch in branch_hashtags else feed.get("hashtags")
    hashtags = _format_hashtags(tags_raw, self_repo)

    created_at = str(run.get("created_at") or "").strip()
    started_dt = parse_datetime_any(run.get("run_started_at") or created_at)
    updated_dt = parse_datetime_any(run.get("updated_at"))
    duration = ""
    if started_dt and updated_dt and updated_dt >= started_dt:
        duration = format_duration(int((updated_dt - started_dt).total_seconds()))

    head_commit = run.get("head_commit") if isinstance(run.get("head_commit"), dict) else {}
    commit_msg = sanitize_public_text(str(head_commit.get("message") or "").splitlines()[0] if head_commit.get("message") else "", self_repo)
    commit_msg = truncate_plain(commit_msg, 120) if commit_msg else str(run.get("head_sha") or "")[:12]
    wf_path = sanitize_public_text(str(run.get("path") or run.get("name") or ""), self_repo)
    summary_url = sanitize_public_url(run.get("html_url"), self_repo)
    if not summary_url and repo:
        summary_url = sanitize_public_url(f"https://github.com/{repo}/actions/runs/{run_id}", self_repo)
    repo_url = sanitize_public_url(f"https://github.com/{repo}", self_repo) if repo else ""

    lines: list[str] = [f"<b>New GitHub Actions job of {esc_text(repo_name)} is complete</b>"]
    if hashtags:
        lines.append(esc_text(hashtags))
    lines.append("")
    if created_at:
        lines.append(f"<b>Creation time:</b> {esc_text(created_at)}")
    if head_branch:
        lines.append(f"<b>Branch:</b> {esc_text(head_branch)}")
    if commit_msg:
        lines.append(f"<b>Commit:</b> {esc_text(commit_msg)}")
    if wf_path:
        lines.append(f"<b>Workflow:</b> {esc_text(wf_path)}")
    if duration:
        lines.append(f"<b>Cost time:</b> {esc_text(duration)}")
    if summary_url:
        lines.append(f"<b>Summary:</b> {esc_text(summary_url)}")

    active_artifacts = [a for a in artifacts if isinstance(a, dict) and not a.get("expired") and str(a.get("name") or "").strip()]
    if active_artifacts:
        lines.append("")
        lines.append("<b>Artifacts:</b>")
        for art in active_artifacts[:6]:
            aname = sanitize_public_text(str(art.get("name") or "").strip(), self_repo)
            asize = human_size(art.get("size_in_bytes"))
            lines.append(esc_text(f"{aname} ({asize})" if asize else aname))

    preview = {"is_disabled": False, "url": repo_url, "prefer_large_media": False} if repo_url else {"is_disabled": True}
    return NewsPost(
        feed_id=str(feed["id"]),
        item_id=f"run:{run_id}",
        title=f"{repo_name} ({head_branch or run_id})",
        text="\n".join(lines).strip(),
        item_url=summary_url,
        link_preview_options=preview,
    )


def fetch_github_actions_posts(
    feed: dict[str, Any],
    seen_ids: set[str],
    *,
    max_artifacts_fetch: int = 3,
    github_token: str = "",
    getter: Callable[..., bytes | str] | None = None,
    self_repo: str = "",
) -> list[NewsPost]:
    """Fetch matching completed GitHub Actions runs and lazily load artifacts only when needed."""
    repo = str(feed.get("repo") or "").strip()
    url = f"https://api.github.com/repos/{repo}/actions/runs?status=completed&per_page=10"
    payload = gh_http.http_get_json(
        url,
        token=github_token,
        timeout=25,
        retries=3,
        user_agent=DEFAULT_USER_AGENT,
        getter=getter,
    )
    raw_runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
    if not isinstance(raw_runs, list):
        raise ValueError(f"Unexpected GitHub Actions payload for {repo}")

    runs = [r for r in raw_runs if isinstance(r, dict)]
    runs.sort(
        key=lambda r: parse_datetime_any(r.get("updated_at") or r.get("created_at")) or _EPOCH_UTC,
        reverse=True,
    )

    posts: list[NewsPost] = []
    art_fetches = 0
    for run in runs:
        if not _matches_actions_filters(run, feed):
            continue
        run_id = run.get("id")
        if not isinstance(run_id, int):
            continue
        item_id = f"run:{run_id}"
        artifacts: list[dict[str, Any]] = []
        # Only query /artifacts for runs not yet recorded (or the newest run if force_post needs it).
        need_artifacts = (item_id not in seen_ids or len(posts) == 0) and art_fetches < max_artifacts_fetch
        if need_artifacts:
            art_fetches += 1
            art_url = f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/artifacts?per_page=10"
            try:
                art_payload = gh_http.http_get_json(
                    art_url,
                    token=github_token,
                    timeout=20,
                    retries=2,
                    user_agent=DEFAULT_USER_AGENT,
                    getter=getter,
                )
                if isinstance(art_payload, dict) and isinstance(art_payload.get("artifacts"), list):
                    artifacts = [a for a in art_payload["artifacts"] if isinstance(a, dict)]
            except Exception as exc:  # noqa: BLE001 - non-fatal enrichment failure
                print(f"::warning::Failed to fetch artifacts for {repo} run {run_id}: {exc}", file=sys.stderr)

        post = format_github_actions_post(feed, run, artifacts, self_repo=self_repo)
        if post is not None:
            posts.append(post)
    return posts


def format_gitlab_commit_post(
    feed: dict[str, Any],
    commit: dict[str, Any],
    *,
    self_repo: str = "",
) -> NewsPost | None:
    """Format a GitLab commit entry for branch-tracked patch/kernel feeds (e.g. SUSFS)."""
    full_sha = str(commit.get("id") or "").strip()
    short_id = str(commit.get("short_id") or full_sha[:8]).strip()
    if not short_id:
        return None
    repo = str(feed.get("repo") or "").strip()
    branch = str(feed.get("branch") or "main").strip()
    title = sanitize_public_text(str(feed.get("title") or repo), self_repo)
    date_str = format_iso_date(commit.get("created_at") or commit.get("committed_date"))
    hashtags = _format_hashtags(feed.get("hashtags"), self_repo)
    web_url = sanitize_public_url(commit.get("web_url"), self_repo)
    if not web_url and repo:
        web_url = sanitize_public_url(f"https://gitlab.com/{repo}/-/commit/{full_sha or short_id}", self_repo)
    author = sanitize_public_text(str(commit.get("author_name") or "").strip(), self_repo)
    raw_msg = str(commit.get("title") or str(commit.get("message") or "").splitlines()[0] if commit.get("message") or commit.get("title") else "")
    msg_line = truncate_plain(sanitize_public_text(raw_msg, self_repo), 160)

    lines: list[str] = [f"<b>{esc_text(title)}</b>", esc_text(date_str)]
    if hashtags:
        lines.append(esc_text(hashtags))
    lines.append("")
    lines.append(f"Branch: <code>{esc_text(branch)}</code>")
    if web_url:
        lines.append(f'Commit: <a href="{esc_attr(web_url)}">{esc_text(short_id)}</a>')
    else:
        lines.append(f"Commit: <code>{esc_text(short_id)}</code>")
    if author:
        lines.append(f"Author: {esc_text(author)}")
    if msg_line:
        lines.append(f"Message: {esc_text(msg_line)}")

    preview = {"is_disabled": False, "url": web_url, "prefer_large_media": False} if web_url else {"is_disabled": True}
    return NewsPost(
        feed_id=str(feed["id"]),
        item_id=f"gl:{branch}:{short_id}",
        title=f"{title} ({short_id})",
        text="\n".join(lines).strip(),
        item_url=web_url,
        link_preview_options=preview,
    )


def fetch_gitlab_commit_posts(
    feed: dict[str, Any],
    *,
    raw_getter: Callable[..., bytes] | None = None,
    self_repo: str = "",
) -> list[NewsPost]:
    """Fetch recent commits on a configured GitLab repository branch."""
    repo = str(feed.get("repo") or "").strip()
    branch = str(feed.get("branch") or "main").strip()
    encoded_repo = urllib.parse.quote(repo, safe="")
    encoded_branch = urllib.parse.quote(branch, safe="")
    url = f"https://gitlab.com/api/v4/projects/{encoded_repo}/repository/commits?ref_name={encoded_branch}&per_page=10"
    headers = {"Accept": "application/json", "User-Agent": DEFAULT_USER_AGENT}
    if raw_getter is not None:
        raw_bytes = raw_getter(url, headers=headers)
    else:
        raw_bytes = gh_http.http_get_bytes(url, headers=headers, timeout=25, retries=3, user_agent=DEFAULT_USER_AGENT)
    payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    if not isinstance(payload, list):
        raise ValueError(f"Unexpected GitLab commits payload for {repo}")

    posts: list[NewsPost] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        post = format_gitlab_commit_post(feed, item, self_repo=self_repo)
        if post is not None:
            posts.append(post)
    return posts


def format_github_commit_post(
    feed: dict[str, Any],
    commit: dict[str, Any],
    *,
    self_repo: str = "",
) -> NewsPost | None:
    """Format a single GitHub commit entry for branch-tracked kernel/source feeds."""
    full_sha = str(commit.get("sha") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{7,40}", full_sha):
        return None
    short_sha = full_sha[:10]
    repo = str(feed.get("repo") or "").strip()
    branch = str(feed.get("branch") or "main").strip()
    title = sanitize_public_text(str(feed.get("title") or repo), self_repo)

    commit_obj = commit.get("commit") if isinstance(commit.get("commit"), dict) else {}
    committer_obj = commit_obj.get("committer") if isinstance(commit_obj.get("committer"), dict) else {}
    author_obj = commit_obj.get("author") if isinstance(commit_obj.get("author"), dict) else {}
    gh_author = commit.get("author") if isinstance(commit.get("author"), dict) else {}

    date_str = format_iso_date(committer_obj.get("date") or author_obj.get("date"))
    author = sanitize_public_text(
        str(author_obj.get("name") or gh_author.get("login") or committer_obj.get("name") or "").strip(),
        self_repo,
    )
    raw_msg = str(commit_obj.get("message") or "")
    first_line = next((ln.strip() for ln in raw_msg.splitlines() if ln.strip()), "")
    msg_line = truncate_plain(sanitize_public_text(first_line, self_repo), 160)

    html_url = sanitize_public_url(commit.get("html_url"), self_repo)
    if not html_url and repo:
        html_url = sanitize_public_url(f"https://github.com/{repo}/commit/{full_sha}", self_repo)
    hashtags = _format_hashtags(feed.get("hashtags"), self_repo)

    lines: list[str] = [f"<b>{esc_text(title)}</b>", esc_text(date_str)]
    if hashtags:
        lines.append(esc_text(hashtags))
    lines.append("")
    lines.append(f"Branch: <code>{esc_text(branch)}</code>")
    if html_url:
        lines.append(f'Commit: <a href="{esc_attr(html_url)}">{esc_text(short_sha)}</a>')
    else:
        lines.append(f"Commit: <code>{esc_text(short_sha)}</code>")
    if author:
        lines.append(f"Author: {esc_text(author)}")
    if msg_line:
        lines.append(f"Message: {esc_text(msg_line)}")

    preview = {"is_disabled": False, "url": html_url, "prefer_large_media": False} if html_url else {"is_disabled": True}
    return NewsPost(
        feed_id=str(feed["id"]),
        item_id=f"gh:{branch}:{short_sha}",
        title=f"{title} ({short_sha})",
        text="\n".join(lines).strip(),
        item_url=html_url,
        link_preview_options=preview,
        meta={
            "sha": full_sha,
            "short_sha": short_sha,
            "author": author,
            "subject": msg_line,
            "date": date_str,
            "url": html_url,
        },
    )


def format_github_commits_group_post(
    feed: dict[str, Any],
    posts: list[NewsPost],
    *,
    prev_item_id: str = "",
    maybe_more: bool = False,
    self_repo: str = "",
) -> NewsPost:
    """Bundle multiple unseen GitHub commits from a single poll into one concise HTML digest."""
    if not posts:
        raise ValueError("posts must be non-empty")
    head = posts[0]
    repo = str(feed.get("repo") or "").strip()
    branch = str(feed.get("branch") or "main").strip()
    title = sanitize_public_text(str(feed.get("title") or repo), self_repo)
    date_str = str(head.meta.get("date") or "") or utc_now_iso()[:10]
    hashtags = _format_hashtags(feed.get("hashtags"), self_repo)
    max_items = min(max(1, int(feed.get("max_commits_per_post") or 8)), 15)
    count_label = f"{len(posts)}+ new" if maybe_more else f"{len(posts)} new"
    head_short = str(head.meta.get("short_sha") or head.item_id.rsplit(":", 1)[-1])

    header_lines: list[str] = [f"<b>{esc_text(title)}</b>", esc_text(date_str)]
    if hashtags:
        header_lines.append(esc_text(hashtags))
    header_lines.extend(
        [
            "",
            f"Branch: <code>{esc_text(branch)}</code>",
            f"Commits: {esc_text(count_label)}",
            "",
        ]
    )

    bullet_lines: list[str] = []
    for p in posts[:max_items]:
        short_sha = str(p.meta.get("short_sha") or p.item_id.rsplit(":", 1)[-1])
        subj = truncate_plain(sanitize_public_text(p.meta.get("subject") or p.title, self_repo), 110)
        author = sanitize_public_text(p.meta.get("author") or "", self_repo)
        curl = sanitize_public_url(p.meta.get("url") or p.item_url, self_repo)
        sha_html = f'<a href="{esc_attr(curl)}"><code>{esc_text(short_sha)}</code></a>' if curl else f"<code>{esc_text(short_sha)}</code>"
        author_part = f" ({esc_text(author)})" if author else ""
        subj_part = f" {esc_text(subj)}" if subj else ""
        bullet_lines.append(f"- {sha_html}{subj_part}{author_part}")

    compare_url = ""
    footer_line = ""
    prev_match = re.fullmatch(
        rf"gh:{re.escape(branch)}:([0-9a-fA-F]{{7,40}})",
        str(prev_item_id or "").strip(),
    )
    prev_sha = prev_match.group(1).lower() if prev_match else ""
    if prev_sha and prev_sha != head_short.lower() and repo:
        compare_url = sanitize_public_url(f"https://github.com/{repo}/compare/{prev_sha}...{head_short}", self_repo)
        if compare_url:
            footer_line = f'Compare: <a href="{esc_attr(compare_url)}">{esc_text(prev_sha)}...{esc_text(head_short)}</a>'
    if not footer_line and repo:
        history_url = sanitize_public_url(
            f"https://github.com/{repo}/commits/{urllib.parse.quote(branch, safe='/')}",
            self_repo,
        )
        if history_url:
            footer_line = f'History: <a href="{esc_attr(history_url)}">{esc_text(repo)} ({esc_text(branch)})</a>'

    def _render(cur_bullets: list[str], extra_count: int) -> str:
        body = [*header_lines, *cur_bullets]
        if extra_count > 0:
            suffix = "" if extra_count == 1 else "s"
            body.append(f"... and {extra_count} more commit{suffix}")
        if footer_line:
            body.extend(["", footer_line])
        return "\n".join(body).strip()

    overflow_count = len(posts) - len(bullet_lines)
    rendered = _render(bullet_lines, overflow_count)
    while len(bullet_lines) > 1 and utf16_len(rendered) > 3900:
        bullet_lines.pop()
        overflow_count += 1
        rendered = _render(bullet_lines, overflow_count)

    return NewsPost(
        feed_id=str(feed["id"]),
        item_id=head.item_id,
        title=f"{title} ({len(posts)} commits, {head_short})",
        text=rendered,
        item_url=compare_url or head.item_url,
        link_preview_options={"is_disabled": True},
        meta=dict(head.meta),
    )


def fetch_github_commit_posts(
    feed: dict[str, Any],
    *,
    github_token: str = "",
    getter: Callable[..., bytes | str] | None = None,
    self_repo: str = "",
) -> list[NewsPost]:
    """Fetch recent commits on a configured GitHub repository branch."""
    repo = str(feed.get("repo") or "").strip()
    if not repo or "/" not in repo:
        raise ValueError(f"github_commits feed '{feed.get('id')}' missing valid 'repo'")
    branch = str(feed.get("branch") or "main").strip()
    encoded_branch = urllib.parse.quote(branch, safe="")
    url = f"https://api.github.com/repos/{repo}/commits?sha={encoded_branch}&per_page=15"
    payload = gh_http.http_get_json(
        url,
        token=github_token,
        timeout=25,
        retries=3,
        user_agent=DEFAULT_USER_AGENT,
        getter=getter,
    )
    if not isinstance(payload, list):
        raise RuntimeError(f"Unexpected GitHub commits payload for {repo}")

    posts: list[NewsPost] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        post = format_github_commit_post(feed, item, self_repo=self_repo)
        if post is not None:
            posts.append(post)
    return posts


def format_asb_post(
    feed: dict[str, Any],
    rel_path: str,
    date_str: str,
    *,
    self_repo: str = "",
) -> NewsPost | None:
    """Format an Android Security Bulletin monthly notice."""
    clean_date = str(date_str or "").strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", clean_date)
    if not m:
        return None
    year, month = int(m.group(1)), int(m.group(2))
    month_label = MONTH_NAMES[month - 1] if 1 <= month <= 12 else clean_date
    bulletin_label = f"{month_label} {year} Android Security Bulletin"

    base_url = safe_url(feed.get("url")) or "https://source.android.com/docs/security/bulletin/asb-overview"
    full_url = sanitize_public_url(urllib.parse.urljoin(base_url, rel_path), self_repo)
    title = sanitize_public_text(str(feed.get("title") or "Android Security Bulletin"), self_repo)
    hashtags = _format_hashtags(feed.get("hashtags"), self_repo)

    lines: list[str] = [f"<b>{esc_text(title)}</b>", esc_text(clean_date)]
    if hashtags:
        lines.append(esc_text(hashtags))
    lines.append("")
    lines.append("Bulletin:")
    if full_url:
        lines.append(f'<a href="{esc_attr(full_url)}">{esc_text(bulletin_label)}</a>')
    else:
        lines.append(esc_text(bulletin_label))

    preview = {"is_disabled": False, "url": full_url, "prefer_large_media": False} if full_url else {"is_disabled": True}
    return NewsPost(
        feed_id=str(feed["id"]),
        item_id=f"asb:{clean_date}",
        title=f"{title} ({clean_date})",
        text="\n".join(lines).strip(),
        item_url=full_url,
        link_preview_options=preview,
    )


def fetch_asb_posts(
    feed: dict[str, Any],
    *,
    raw_getter: Callable[..., bytes] | None = None,
    self_repo: str = "",
) -> list[NewsPost]:
    """Fetch Android Security Bulletin overview page and extract newest bulletin dates."""
    url = safe_url(feed.get("url")) or "https://source.android.com/docs/security/bulletin/asb-overview"
    headers = {"User-Agent": RSS_USER_AGENT, "Accept": "text/html,application/xhtml+xml;q=0.9"}
    if raw_getter is not None:
        raw_bytes = raw_getter(url, headers=headers)
    else:
        raw_bytes = gh_http.http_get_bytes(url, headers=headers, timeout=25, retries=3, user_agent=RSS_USER_AGENT)
    html_text = raw_bytes.decode("utf-8", errors="replace")

    by_date: dict[str, str] = {}
    for rel_path, date_str in re.findall(r"(/docs/security/bulletin/(?:20\d{2}/)?(20\d{2}-\d{2}-\d{2}))", html_text):
        if date_str not in by_date:
            by_date[date_str] = rel_path

    posts: list[NewsPost] = []
    for date_str in sorted(by_date.keys(), reverse=True)[:6]:
        post = format_asb_post(feed, by_date[date_str], date_str, self_repo=self_repo)
        if post is not None:
            posts.append(post)
    return posts


def _fetch_posts_for_feed(
    feed: dict[str, Any],
    seen_set: set[str],
    *,
    github_token: str = "",
    api_getter: Callable[..., bytes | str] | None = None,
    raw_getter: Callable[..., bytes] | None = None,
    self_repo: str = "",
) -> list[NewsPost]:
    ftype = str(feed.get("type") or "").strip()
    if ftype == "github_release":
        return fetch_github_release_posts(
            feed,
            github_token=github_token,
            getter=api_getter,
            self_repo=self_repo,
        )
    if ftype == "rss":
        return fetch_rss_posts(
            feed,
            raw_getter=raw_getter,
            self_repo=self_repo,
        )
    if ftype == "github_actions":
        return fetch_github_actions_posts(
            feed,
            seen_set,
            github_token=github_token,
            getter=api_getter,
            self_repo=self_repo,
        )
    if ftype == "gitlab_commits":
        return fetch_gitlab_commit_posts(
            feed,
            raw_getter=raw_getter,
            self_repo=self_repo,
        )
    if ftype == "github_commits":
        return fetch_github_commit_posts(
            feed,
            github_token=github_token,
            getter=api_getter,
            self_repo=self_repo,
        )
    if ftype == "asb":
        return fetch_asb_posts(
            feed,
            raw_getter=raw_getter,
            self_repo=self_repo,
        )
    raise ValueError(f"Unsupported feed type '{ftype}'")
