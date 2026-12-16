"""Unit & integration tests for the automated Telegram News Feed."""

from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import news_feed as nf  # noqa: E402
import validate as validate_mod  # noqa: E402

NODE = shutil.which("node")
EMOJI_RE = re.compile(r"[\U0001F000-\U0001FAFF\u2139\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")

SAMPLE_PHORONIX_RSS = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:media="http://search.yahoo.com/mrss/">
  <channel>
    <title>Phoronix</title>
    <link>https://www.phoronix.com/</link>
    <item>
      <title>Linux 7.4-rc7 To Fix An LLC Scheduling Performance Regression \xf0\x9f\x94\xa5</title>
      <link>https://www.phoronix.com/news/Linux-7.4-rc7-LLC</link>
      <guid>https://www.phoronix.com/news/Linux-7.4-rc7-LLC</guid>
      <description>Tomorrow&amp;#039;s Linux 7.4-rc7 kernel is set to fix a performance regression around Last Level Cache scheduling.</description>
      <pubDate>Fri, 12 Dec 2026 22:12:00 +0000</pubDate>
      <media:content url="https://www.phoronix.com/assets/categories/linuxkernel.jpg" medium="image" />
    </item>
    <item>
      <title>FreeBSD Funding For AI Security</title>
      <link>https://www.phoronix.com/news/FreeBSD-AI</link>
      <guid>https://www.phoronix.com/news/FreeBSD-AI</guid>
      <description>Unrelated BSD announcement with no matching keyword.</description>
      <pubDate>Fri, 12 Dec 2026 20:00:00 +0000</pubDate>
    </item>
  </channel>
</rss>
"""

SAMPLE_KERNEL_ORG_RSS = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Latest Linux Kernel Versions</title>
  <item>
    <title>7.3.9: stable</title>
    <link>https://www.kernel.org/</link>
    <description>
      &lt;table&gt;
        &lt;tr&gt;&lt;th align="right"&gt;Version:&lt;/th&gt;&lt;td&gt;&lt;strong&gt;7.3.9&lt;/strong&gt; (stable)&lt;/td&gt;&lt;/tr&gt;
        &lt;tr&gt;&lt;th align="right"&gt;Released:&lt;/th&gt;&lt;td&gt;2026-12-14&lt;/td&gt;&lt;/tr&gt;
        &lt;tr&gt;&lt;th align="right"&gt;Source:&lt;/th&gt;&lt;td&gt;&lt;a href="https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-7.3.9.tar.xz"&gt;linux-7.3.9.tar.xz&lt;/a&gt;&lt;/td&gt;&lt;/tr&gt;
        &lt;tr&gt;&lt;th align="right"&gt;ChangeLog:&lt;/th&gt;&lt;td&gt;&lt;a href="https://cdn.kernel.org/pub/linux/kernel/v7.x/ChangeLog-7.3.9"&gt;ChangeLog-7.3.9&lt;/a&gt;&lt;/td&gt;&lt;/tr&gt;
      &lt;/table&gt;
    </description>
    <pubDate>Mon, 14 Dec 2026 10:19:44 -0000</pubDate>
    <guid isPermaLink="false">kernel.org,stable,7.3.9,2026-12-14</guid>
  </item>
</channel></rss>
"""

SAMPLE_ATOM_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Kernel Updates</title>
  <entry>
    <id>tag:kernel,2026:arm64-sched</id>
    <title>arm64: scheduler improvements &amp; fixes</title>
    <link rel="alternate" href="https://example.org/arm64-sched" />
    <updated>2026-12-15T12:00:00Z</updated>
    <category term="ARM64" />
    <summary>Scheduler tweaks improve ARM64 big.LITTLE efficiency.</summary>
  </entry>
</feed>
"""


class TestNewsFeedHelpers(unittest.TestCase):
    def test_resolve_telegram_targets_isolation_and_fallback(self) -> None:
        # Separate news channel must NOT inherit public build channel topic ID.
        self.assertEqual(
            nf.resolve_telegram_targets(
                news_chat_id="@news_chan, -100999:77, @news_chan",
                news_topic_id="",
                fallback_chat_id="-100111",
                fallback_topic_id="42",
            ),
            [("@news_chan", ""), ("-100999", "77")],
        )
        # Explicit TELEGRAM_NEWS_TOPIC_ID applies only to TELEGRAM_NEWS_CHAT_ID.
        self.assertEqual(
            nf.resolve_telegram_targets(
                news_chat_id="-100888",
                news_topic_id="55",
                fallback_chat_id="-100111",
                fallback_topic_id="42",
            ),
            [("-100888", "55")],
        )
        # Fallback inherits build channel topic when TELEGRAM_NEWS_CHAT_ID is empty.
        self.assertEqual(
            nf.resolve_telegram_targets(
                news_chat_id="",
                news_topic_id="55",
                fallback_chat_id="-100111",
                fallback_topic_id="42",
            ),
            [("-100111", "42")],
        )

    def test_sanitize_public_text_strips_emojis_and_preserves_github_urls(self) -> None:
        raw = "Hot \U0001f525 update see https://github.com/tekocheng/kernel-builder/releases/tag/r1 and https://github.com/tiann/KernelSU/releases/tag/v3.3.2"
        cleaned = nf.sanitize_public_text(raw, self_repo="tekocheng/kernel-builder")
        self.assertNotRegex(cleaned, EMOJI_RE)
        self.assertIn("https://github.com/tekocheng/kernel-builder/releases/tag/r1", cleaned)
        self.assertIn("https://github.com/tiann/KernelSU/releases/tag/v3.3.2", cleaned)

    def test_state_marker_roundtrip_and_comment_dash_escaping(self) -> None:
        state = {
            "v": 1,
            "updated_at": "2026-12-16T00:00:00Z",
            "feeds": {
                "llvm": {
                    "seen_ids": ["rel:llvmorg-23.1.8"],
                    "last_id": "rel:llvmorg-23.1.8",
                    "last_title": "foo -- bar",
                    "last_posted_at": "2026-12-15T12:20:00Z",
                    "last_checked_at": "2026-12-16T00:00:00Z",
                    "last_error": "",
                }
            },
        }
        body = nf.render_state_body(state)
        self.assertNotIn("foo -- bar", body)
        self.assertIn("<!-- telegram-news-state:", body)
        parsed = nf.parse_state_body(body)
        self.assertEqual(parsed["feeds"]["llvm"]["last_title"], "foo -- bar")
        self.assertEqual(parsed["feeds"]["llvm"]["seen_ids"], ["rel:llvmorg-23.1.8"])


class TestNewsFeedFetchAndFormat(unittest.TestCase):
    def test_github_release_llvm_and_kernelsu_formatting(self) -> None:
        llvm_feed = {
            "id": "llvm",
            "type": "github_release",
            "repo": "llvm/llvm-project",
            "title": "LLVM Update",
            "enabled": True,
            "hashtags": ["#LLVM"],
            "tag_display_strip_prefix": "llvmorg-",
            "tag_display_prefix": "LLVM ",
            "tag_exclude_regex": "(?i)(-rc|-init|alpha|beta)",
            "assets_inline_max": 5,
            "extra_links": [
                {"label": "Slim LLVM toolchains", "text": "Here", "url": "https://mirrors.edge.kernel.org/pub/tools/llvm/files/"}
            ],
        }
        ksu_feed = {
            "id": "kernelsu",
            "type": "github_release",
            "repo": "tiann/KernelSU",
            "title": "KernelSU Update",
            "enabled": True,
            "hashtags": ["#KernelSU"],
            "highlight_apk": True,
            "assets_inline_max": 5,
        }
        suki_feed = {
            "id": "sukisu-nova",
            "type": "github_release",
            "repo": "SukiSU-Nova/SukiSU-Nova",
            "title": "SukiSU Nova Update",
            "enabled": True,
            "hashtags": ["#SukiSU", "#KernelSU"],
            "highlight_apk": True,
            "apk_regex": r"(?i)(arm64-v8a|universal).*\.apk$",
            "assets_inline_max": 5,
        }

        def mock_get(url: str, headers: dict[str, str] | None = None) -> bytes:
            if "llvm/llvm-project" in url:
                return json.dumps(
                    [
                        {"tag_name": "llvmorg-24.0.0-rc1", "draft": False, "prerelease": True, "published_at": "2026-12-16T00:00:00Z", "assets": []},
                        {"tag_name": "llvmorg-23.1.9-init", "draft": False, "prerelease": False, "published_at": "2026-12-15T18:00:00Z", "assets": []},
                        {
                            "tag_name": "llvmorg-23.1.8",
                            "draft": False,
                            "prerelease": False,
                            "published_at": "2026-12-15T12:17:35Z",
                            "html_url": "https://github.com/llvm/llvm-project/releases/tag/llvmorg-23.1.8",
                            "assets": [{"name": f"asset-{i}.tar.xz", "size": 1024} for i in range(8)],
                        },
                    ]
                ).encode("utf-8")
            if "tiann/KernelSU" in url:
                return json.dumps(
                    [
                        {"tag_name": "draft-rel", "draft": True, "prerelease": False, "assets": []},
                        {
                            "tag_name": "v3.3.2",
                            "draft": False,
                            "prerelease": False,
                            "published_at": "2026-12-12T11:05:56Z",
                            "html_url": "https://github.com/tiann/KernelSU/releases/tag/v3.3.2",
                            "assets": [
                                *[
                                    {"name": f"boot-{i}.img.gz", "size": 1000, "browser_download_url": f"https://example.org/{i}"}
                                    for i in range(6)
                                ],
                                {
                                    "name": "KernelSU_v3.3.2_32767-release.apk",
                                    "size": int(14.2 * 1024 * 1024),
                                    "browser_download_url": "https://github.com/tiann/KernelSU/releases/download/v3.3.2/KernelSU_v3.3.2_32767-release.apk",
                                },
                            ],
                        },
                    ]
                ).encode("utf-8")
            if "SukiSU-Nova" in url:
                return json.dumps(
                    [
                        {
                            "tag_name": "v3.0.0",
                            "draft": False,
                            "prerelease": False,
                            "published_at": "2026-11-15T17:07:46Z",
                            "html_url": "https://github.com/SukiSU-Nova/SukiSU-Nova/releases/tag/v3.0.0",
                            "assets": [
                                {"name": "SukiSU_arm64-v8a.apk", "size": 10 * 1024 * 1024, "browser_download_url": "https://example.org/arm64.apk"},
                                {"name": "SukiSU_x86_64.apk", "size": 10 * 1024 * 1024, "browser_download_url": "https://example.org/x86.apk"},
                                {"name": "anykernel.zip", "size": 5 * 1024 * 1024, "browser_download_url": "https://example.org/ak3.zip"},
                            ],
                        }
                    ]
                ).encode("utf-8")
            raise AssertionError(f"Unexpected URL: {url}")

        llvm_posts = nf.fetch_github_release_posts(llvm_feed, getter=mock_get)
        self.assertEqual(len(llvm_posts), 1)
        lt = llvm_posts[0].text
        self.assertIn("<b>LLVM Update</b>\n2026-12-15\n#LLVM", lt)
        self.assertIn('<a href="https://github.com/llvm/llvm-project/releases/tag/llvmorg-23.1.8">LLVM 23.1.8</a>', lt)
        self.assertIn('There are too many, see <a href="https://github.com/llvm/llvm-project/releases/tag/llvmorg-23.1.8">here</a>', lt)
        self.assertIn('Slim LLVM toolchains:\n<a href="https://mirrors.edge.kernel.org/pub/tools/llvm/files/">Here</a>', lt)
        self.assertEqual(llvm_posts[0].link_preview_options["url"], "https://github.com/llvm/llvm-project/releases/tag/llvmorg-23.1.8")

        ksu_posts = nf.fetch_github_release_posts(ksu_feed, getter=mock_get)
        self.assertEqual(len(ksu_posts), 1)
        kt = ksu_posts[0].text
        self.assertIn("<b>KernelSU Update</b>\n2026-12-12\n#KernelSU", kt)
        self.assertIn("Download apk:\n<a href=\"https://github.com/tiann/KernelSU/releases/download/v3.3.2/KernelSU_v3.3.2_32767-release.apk\">KernelSU_v3.3.2_32767-release.apk</a> (14.2 MB)", kt)

        suki_posts = nf.fetch_github_release_posts(suki_feed, getter=mock_get)
        self.assertEqual(len(suki_posts), 1)
        self.assertIn("SukiSU_arm64-v8a.apk", suki_posts[0].text)
        self.assertNotIn("SukiSU_x86_64.apk", suki_posts[0].text)
        self.assertIn('<a href="https://example.org/ak3.zip">anykernel.zip</a> (5.0 MB)', suki_posts[0].text)

    def test_rss_phoronix_kernel_org_atom_and_photo_fallback(self) -> None:
        ph_feed = {
            "id": "phoronix-linux",
            "type": "rss",
            "url": "https://www.phoronix.com/rss.php",
            "title": "Phoronix",
            "subtitle": "Linux Kernel",
            "enabled": True,
            "hashtags": ["#Phoronix", "#LinuxKernel"],
            "include_keywords": ["kernel", "linux "],
        }
        korg_feed = {
            "id": "kernel-org",
            "type": "rss",
            "url": "https://www.kernel.org/feeds/kdist.xml",
            "title": "Linux Kernel Update",
            "format_style": "kernel_org",
            "enabled": True,
            "hashtags": ["#KernelOrg", "#LinuxKernel"],
            "include_keywords": ["stable"],
        }
        atom_feed = {
            "id": "atom-feed",
            "type": "rss",
            "url": "https://example.org/atom.xml",
            "title": "Atom",
            "enabled": True,
            "hashtags": ["#Linux"],
        }

        ph_posts = nf.fetch_rss_posts(ph_feed, raw_getter=lambda u, headers=None: SAMPLE_PHORONIX_RSS)
        self.assertEqual(len(ph_posts), 1)
        self.assertNotRegex(ph_posts[0].text, EMOJI_RE)
        self.assertIn("Tomorrow's Linux 7.4-rc7 kernel", ph_posts[0].text)
        self.assertIn("12 December 2026 - <i>Linux Kernel</i>", ph_posts[0].text)
        self.assertEqual(ph_posts[0].photo_url, "https://www.phoronix.com/assets/categories/linuxkernel.jpg")
        self.assertTrue(ph_posts[0].link_preview_options.get("show_above_text"))

        # Verify sendPhoto fails over to sendMessage cleanly.
        sent_methods: list[str] = []

        def fake_tg_post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
            method = url.rsplit("/", 1)[-1]
            sent_methods.append(method)
            if method == "sendPhoto":
                raise RuntimeError("Telegram sendPhoto rejected URL")
            return {"ok": True, "result": {"message_id": 10}}

        delivered = nf.send_news_post("123:TOK", [("@news", "")], ph_posts[0], poster=fake_tg_post, post_delay=0)
        self.assertEqual(delivered, 1)
        self.assertEqual(sent_methods, ["sendPhoto", "sendMessage"])

        korg_posts = nf.fetch_rss_posts(korg_feed, raw_getter=lambda u, headers=None: SAMPLE_KERNEL_ORG_RSS)
        self.assertEqual(len(korg_posts), 1)
        self.assertIn("Release:\n7.3.9 (stable)", korg_posts[0].text)
        self.assertIn("linux-7.3.9.tar.xz", korg_posts[0].text)
        self.assertIn("ChangeLog-7.3.9", korg_posts[0].text)
        self.assertTrue(korg_posts[0].link_preview_options.get("is_disabled"))

        atom_posts = nf.fetch_rss_posts(atom_feed, raw_getter=lambda u, headers=None: SAMPLE_ATOM_XML)
        self.assertEqual(len(atom_posts), 1)
        self.assertIn("ARM64", atom_posts[0].text)

    def test_awesome_android_root_highlights_and_fc_barcelona_bbc_rss(self) -> None:
        aar_feed = {
            "id": "awesome-android-root",
            "type": "github_release",
            "repo": "awesome-android-root/awesome-android-root",
            "title": "Awesome Android Root Update",
            "enabled": True,
            "directory": False,
            "hashtags": ["#AndroidRoot", "#AwesomeRoot"],
            "tag_display_prefix": "Awesome Android Root ",
            "include_highlights": True,
            "highlights_max_lines": 3,
            "extra_links": [
                {"label": "Browse full list", "text": "Here", "url": "https://awesome-android-root.xyz"},
            ],
        }
        rel = {
            "tag_name": "v2026.12.16",
            "name": "v2026.12.16",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-12-16T08:00:00Z",
            "html_url": "https://github.com/awesome-android-root/awesome-android-root/releases/tag/v2026.12.16",
            "body": "\n".join([
                "## What's Changed",
                "- Added **ZygiskNext** [docs](https://example.org/zn) \U0001f525",
                "- Added **zygisknext** `docs`",
                "* Updated [PlayIntegrityFork](https://example.org/pif) notes",
                "- Fixed `SUSFS` section",
                "- Fourth bullet skipped due to limit",
                "- Full Changelog: https://github.com/awesome-android-root/awesome-android-root/compare/a...b",
            ]),
            "assets": [],
        }
        post = nf.format_github_release_post(aar_feed, rel)
        self.assertIsNotNone(post)
        assert post is not None
        self.assertNotRegex(post.text, EMOJI_RE)
        self.assertIn("Highlights:", post.text)
        self.assertIn("- Added ZygiskNext docs", post.text)
        self.assertIn("- Updated PlayIntegrityFork notes", post.text)
        self.assertIn("- Fixed SUSFS section", post.text)
        self.assertNotIn("Fourth bullet", post.text)
        self.assertNotIn("Full Changelog", post.text)
        self.assertIn('<a href="https://awesome-android-root.xyz">Here</a>', post.text)

        barca_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>BBC Sport - Barcelona</title>
  <item>
    <title>Barcelona win El Clasico 3-1 \xe2\x9a\xbd</title>
    <link>https://www.bbc.com/sport/football/articles/c123456</link>
    <guid>https://www.bbc.com/sport/football/articles/c123456</guid>
    <description>Hansi Flick praised his squad after the victory.</description>
    <pubDate>Tue, 16 Dec 2026 07:00:00 GMT</pubDate>
    <media:thumbnail xmlns:media="http://search.yahoo.com/mrss/" url="https://ichef.bbci.co.uk/test-large.jpg" />
  </item>
</channel></rss>"""
        barca_feed = {
            "id": "fc-barcelona",
            "type": "rss",
            "url": "https://feeds.bbci.co.uk/sport/football/teams/barcelona/rss.xml",
            "title": "FC Barcelona",
            "subtitle": "BBC Sport",
            "enabled": True,
            "respect_quiet_hours": True,
            "link_preview_only": True,
            "hashtags": ["#FCBarcelona", "#OOT"],
            "max_posts_per_run": 1,
        }
        barca_posts = nf.fetch_rss_posts(barca_feed, raw_getter=lambda u, headers=None: barca_rss)
        self.assertEqual(len(barca_posts), 1)
        self.assertNotRegex(barca_posts[0].text, EMOJI_RE)
        self.assertEqual(barca_posts[0].photo_url, "")
        self.assertEqual(
            barca_posts[0].link_preview_options,
            {
                "is_disabled": False,
                "url": "https://www.bbc.com/sport/football/articles/c123456",
                "prefer_small_media": True,
                "show_above_text": False,
            },
        )
        self.assertIn(
            '<b><a href="https://www.bbc.com/sport/football/articles/c123456">Barcelona win El Clasico 3-1</a></b>',
            barca_posts[0].text,
        )
        self.assertIn("16 December 2026 - <i>BBC Sport</i>", barca_posts[0].text)
        self.assertIn("Hansi Flick praised his squad after the victory.", barca_posts[0].text)
        self.assertIn("#FCBarcelona #OOT", barca_posts[0].text)

    def test_github_actions_pzqqt_ci_and_lazy_artifacts(self) -> None:
        ci_feed = {
            "id": "pzqqt-marble-ci",
            "type": "github_actions",
            "repo": "Pzqqt/android_kernel_xiaomi_marble",
            "title": "Bouquet / Melt CI",
            "enabled": True,
            "hashtags": ["#BouquetKernel"],
            "branch_hashtags": {"melt": ["#MeltKernel"]},
            "conclusions": ["success"],
            "workflows": [".github/workflows/build.yml"],
        }
        artifact_calls: list[int] = []

        def mock_get(url: str, headers: dict[str, str] | None = None) -> bytes:
            if "/actions/runs?" in url:
                return json.dumps(
                    {
                        "workflow_runs": [
                            {
                                "id": 102,
                                "conclusion": "success",
                                "head_branch": "melt",
                                "path": ".github/workflows/build.yml",
                                "created_at": "2026-12-12T10:00:00Z",
                                "run_started_at": "2026-12-12T10:00:00Z",
                                "updated_at": "2026-12-12T10:31:04Z",
                                "html_url": "https://github.com/Pzqqt/android_kernel_xiaomi_marble/actions/runs/102",
                                "head_commit": {"message": "Merge upstream updates\n\nDetails ignored"},
                            },
                            {
                                "id": 101,
                                "conclusion": "success",
                                "head_branch": "bouquet_ci",
                                "path": ".github/workflows/build.yml",
                                "created_at": "2026-12-11T10:00:00Z",
                                "run_started_at": "2026-12-11T10:00:00Z",
                                "updated_at": "2026-12-11T10:20:00Z",
                                "html_url": "https://github.com/Pzqqt/android_kernel_xiaomi_marble/actions/runs/101",
                                "head_commit": {"message": "Already seen run"},
                            },
                        ]
                    }
                ).encode("utf-8")
            m = re.search(r"/actions/runs/(\d+)/artifacts", url)
            if m:
                rid = int(m.group(1))
                artifact_calls.append(rid)
                return json.dumps(
                    {
                        "artifacts": [
                            {"name": "Melt-Kernel-ci-20261212.zip", "size_in_bytes": int(27.6 * 1024 * 1024), "expired": False}
                        ]
                    }
                ).encode("utf-8")
            raise AssertionError(f"Unexpected URL: {url}")

        posts = nf.fetch_github_actions_posts(ci_feed, {"run:101"}, getter=mock_get)
        self.assertEqual(len(posts), 2)
        # Artifacts should ONLY have been queried for unseen run 102, not already-seen run 101!
        self.assertEqual(artifact_calls, [102])
        txt = posts[0].text
        self.assertIn("New GitHub Actions job of android_kernel_xiaomi_marble is complete", txt)
        self.assertIn("#MeltKernel", txt)
        self.assertIn("<b>Cost time:</b> 31m 4s", txt)
        self.assertIn("Melt-Kernel-ci-20261212.zip (27.6 MB)", txt)


class TestNewsFeedOrchestrationAndSafety(unittest.TestCase):
    def _make_config(self, tmp: Path) -> Path:
        cfg_path = tmp / "news-feeds.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "defaults": {"max_posts_per_run": 2},
                    "feeds": [
                        {"id": "llvm", "type": "github_release", "repo": "llvm/llvm-project", "title": "LLVM Update", "enabled": True, "hashtags": ["#LLVM"]},
                        {"id": "broken", "type": "rss", "url": "https://broken.invalid/rss", "title": "Broken", "enabled": True, "hashtags": ["#RSS"]},
                    ],
                }
            ),
            encoding="utf-8",
        )
        return cfg_path

    def test_cold_start_steady_state_force_dry_run_and_fault_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg_path = self._make_config(tmp)
            state_path = tmp / "state.json"
            store = nf.FileStateStore(state_path)

            releases = [
                {"tag_name": "v2", "draft": False, "prerelease": False, "published_at": "2026-12-16T00:00:00Z", "html_url": "https://github.com/llvm/llvm-project/releases/tag/v2", "assets": []},
                {"tag_name": "v1", "draft": False, "prerelease": False, "published_at": "2026-12-15T00:00:00Z", "html_url": "https://github.com/llvm/llvm-project/releases/tag/v1", "assets": []},
            ]
            posted_msgs: list[str] = []

            def api_get(url: str, headers: dict[str, str] | None = None) -> bytes:
                return json.dumps(releases).encode("utf-8")

            def fail_rss(url: str, headers: dict[str, str] | None = None) -> bytes:
                raise urllib.error.URLError("DNS error")

            def tg_post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
                posted_msgs.append(payload.get("text") or payload.get("caption") or "")
                return {"ok": True, "result": {"message_id": len(posted_msgs)}}

            # 1. Cold start: seeds llvm (posts 0), isolates broken RSS error, records error in state.
            res1 = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                bot_token="123:TOK",
                targets=[("@news", "")],
                api_getter=api_get,
                raw_getter=fail_rss,
                tg_poster=tg_post,
                post_delay=0,
            )
            self.assertEqual(res1["seeded"], 1)
            self.assertEqual(res1["posted"], 0)
            self.assertEqual(res1["failed"], 1)
            self.assertEqual(posted_msgs, [])
            st1 = store.load()
            self.assertIn("rel:v2", st1["feeds"]["llvm"]["seen_ids"])
            self.assertIn("DNS error", st1["feeds"]["broken"]["last_error"])

            # 2. Steady state with two new releases -> posts v3 then v4 (oldest-to-newest).
            releases.insert(
                0,
                {"tag_name": "v3", "draft": False, "prerelease": False, "published_at": "2026-12-16T02:00:00Z", "html_url": "https://github.com/llvm/llvm-project/releases/tag/v3", "assets": []},
            )
            releases.insert(
                0,
                {"tag_name": "v4", "draft": False, "prerelease": False, "published_at": "2026-12-16T04:00:00Z", "html_url": "https://github.com/llvm/llvm-project/releases/tag/v4", "assets": []},
            )
            res2 = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                feed_filter="llvm",
                bot_token="123:TOK",
                targets=[("@news", "")],
                api_getter=api_get,
                tg_poster=tg_post,
                post_delay=0,
            )
            self.assertEqual(res2["posted"], 2)
            self.assertIn(">v3<", posted_msgs[0])
            self.assertIn(">v4<", posted_msgs[1])

            # 3. Dry run on force_post mutates neither Telegram nor state.
            before_raw = state_path.read_text(encoding="utf-8")
            res3 = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                feed_filter="llvm",
                dry_run=True,
                force_post=True,
                bot_token="",
                targets=[],
                api_getter=api_get,
                tg_poster=tg_post,
                post_delay=0,
            )
            self.assertEqual(res3["posted"], 1)
            self.assertEqual(len(posted_msgs), 2)
            self.assertEqual(state_path.read_text(encoding="utf-8"), before_raw)

            # 4. Live force_post sends newest v4 once.
            res4 = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                feed_filter="llvm",
                force_post=True,
                bot_token="123:TOK",
                targets=[("@news", "")],
                api_getter=api_get,
                tg_poster=tg_post,
                post_delay=0,
            )
            self.assertEqual(res4["posted"], 1)
            self.assertEqual(len(posted_msgs), 3)

            # 5. Unconfigured live run skips cleanly without failing.
            res5 = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                bot_token="",
                targets=[],
                api_getter=api_get,
            )
            self.assertTrue(res5["skipped_unconfigured"])

    def test_validate_news_feeds_and_internal_tag_protection(self) -> None:
        # Validate shipped config/news-feeds.json cleanly.
        validate_mod.validate_news_feeds(ROOT / "config" / "news-feeds.json")

        # Validate malformed config rejection.
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.json"
            cfg = json.loads((ROOT / "config" / "news-feeds.json").read_text(encoding="utf-8"))
            cfg_bad_re = copy.deepcopy(cfg)
            cfg_bad_re["feeds"][0]["tag_exclude_regex"] = "[unclosed"
            bad.write_text(json.dumps(cfg_bad_re), encoding="utf-8")
            with self.assertRaisesRegex(validate_mod.ValidationError, "tag_exclude_regex"):
                validate_mod.validate_news_feeds(bad)

            cfg_bad_type = copy.deepcopy(cfg)
            cfg_bad_type["feeds"][0]["type"] = "twitter"
            bad.write_text(json.dumps(cfg_bad_type), encoding="utf-8")
            with self.assertRaisesRegex(validate_mod.ValidationError, "unsupported type"):
                validate_mod.validate_news_feeds(bad)

            cfg_bad_qh = copy.deepcopy(cfg)
            cfg_bad_qh["defaults"]["quiet_hours"]["start_hour"] = 25
            bad.write_text(json.dumps(cfg_bad_qh), encoding="utf-8")
            with self.assertRaisesRegex(validate_mod.ValidationError, "start_hour"):
                validate_mod.validate_news_feeds(bad)

            cfg_bad_topic = copy.deepcopy(cfg)
            cfg_bad_topic["feeds"][0]["topic_id"] = "abc"
            bad.write_text(json.dumps(cfg_bad_topic), encoding="utf-8")
            with self.assertRaisesRegex(validate_mod.ValidationError, "topic_id"):
                validate_mod.validate_news_feeds(bad)

            cfg_bad_gl = copy.deepcopy(cfg)
            gl_idx = next(i for i, f in enumerate(cfg_bad_gl["feeds"]) if f["type"] == "gitlab_commits")
            cfg_bad_gl["feeds"][gl_idx]["branch"] = ""
            bad.write_text(json.dumps(cfg_bad_gl), encoding="utf-8")
            with self.assertRaisesRegex(validate_mod.ValidationError, "branch"):
                validate_mod.validate_news_feeds(bad)

            cfg_bad_gc = copy.deepcopy(cfg)
            gc_idx = next(i for i, f in enumerate(cfg_bad_gc["feeds"]) if f["type"] == "github_commits")
            cfg_bad_gc["feeds"][gc_idx]["branch"] = "  "
            bad.write_text(json.dumps(cfg_bad_gc), encoding="utf-8")
            with self.assertRaisesRegex(validate_mod.ValidationError, "branch"):
                validate_mod.validate_news_feeds(bad)

            cfg_bad_gc_repo = copy.deepcopy(cfg)
            cfg_bad_gc_repo["feeds"][gc_idx]["repo"] = "invalid-repo"
            bad.write_text(json.dumps(cfg_bad_gc_repo), encoding="utf-8")
            with self.assertRaisesRegex(validate_mod.ValidationError, "repo"):
                validate_mod.validate_news_feeds(bad)

            cfg_bad_gc_grp = copy.deepcopy(cfg)
            cfg_bad_gc_grp["feeds"][gc_idx]["group_commits"] = "yes"
            bad.write_text(json.dumps(cfg_bad_gc_grp), encoding="utf-8")
            with self.assertRaisesRegex(validate_mod.ValidationError, "group_commits"):
                validate_mod.validate_news_feeds(bad)

            cfg_bad_gc_max = copy.deepcopy(cfg)
            cfg_bad_gc_max["feeds"][gc_idx]["max_commits_per_post"] = 0
            bad.write_text(json.dumps(cfg_bad_gc_max), encoding="utf-8")
            with self.assertRaisesRegex(validate_mod.ValidationError, "max_commits_per_post"):
                validate_mod.validate_news_feeds(bad)

            cfg_bad_act_type = copy.deepcopy(cfg)
            cfg_bad_act_type["feeds"][0]["admin_build_actions"] = "build-aospa"
            bad.write_text(json.dumps(cfg_bad_act_type), encoding="utf-8")
            with self.assertRaisesRegex(validate_mod.ValidationError, "admin_build_actions"):
                validate_mod.validate_news_feeds(bad)

            cfg_bad_act_val = copy.deepcopy(cfg)
            cfg_bad_act_val["feeds"][0]["admin_build_actions"] = ["unknown-action"]
            bad.write_text(json.dumps(cfg_bad_act_val), encoding="utf-8")
            with self.assertRaisesRegex(validate_mod.ValidationError, "admin_build_actions"):
                validate_mod.validate_news_feeds(bad)

            cfg_bad_hl_bool = copy.deepcopy(cfg)
            cfg_bad_hl_bool["feeds"][0]["include_highlights"] = "yes"
            bad.write_text(json.dumps(cfg_bad_hl_bool), encoding="utf-8")
            with self.assertRaisesRegex(validate_mod.ValidationError, "include_highlights"):
                validate_mod.validate_news_feeds(bad)

            for bad_hl_max in (0, -2, True):
                cfg_bad_hl_max = copy.deepcopy(cfg)
                cfg_bad_hl_max["feeds"][0]["highlights_max_lines"] = bad_hl_max
                bad.write_text(json.dumps(cfg_bad_hl_max), encoding="utf-8")
                with self.assertRaisesRegex(validate_mod.ValidationError, "highlights_max_lines"):
                    validate_mod.validate_news_feeds(bad)

        by_id = {f["id"]: f for f in cfg["feeds"]}
        self.assertEqual(len(cfg["feeds"]), 28)
        for new_id in (
            "zygisk-next",
            "brene",
            "morphe-manager",
            "morphe-patches",
            "microg-re",
            "awesome-android-root",
            "fc-barcelona",
        ):
            self.assertIn(new_id, by_id)
            self.assertTrue(by_id[new_id]["enabled"])
        for morph_id in ("morphe-manager", "morphe-patches", "microg-re"):
            self.assertFalse(by_id[morph_id]["include_prerelease"])
        self.assertTrue(by_id["awesome-android-root"]["include_highlights"])
        self.assertEqual(by_id["awesome-android-root"]["highlights_max_lines"], 6)
        self.assertFalse(by_id["awesome-android-root"]["directory"])
        self.assertTrue(by_id["fc-barcelona"]["respect_quiet_hours"])
        self.assertTrue(by_id["fc-barcelona"]["link_preview_only"])
        self.assertEqual(by_id["fc-barcelona"]["hashtags"], ["#FCBarcelona", "#OOT"])

        # Protect telegram-news-state in bot/worker.js and news_feed constants.
        self.assertEqual(nf.STATE_RELEASE_TAG, "telegram-news-state")
        worker_js = (ROOT / "bot" / "src" / "core.js").read_text(encoding="utf-8")
        self.assertIn("telegram-news-state", worker_js)

    def test_gitlab_commits_and_asb_adapters(self) -> None:
        gl_feed = {
            "id": "susfs-510",
            "type": "gitlab_commits",
            "repo": "simonpunk/susfs4ksu",
            "branch": "gki-android12-5.10",
            "title": "SUSFS 5.10 Update",
            "enabled": True,
            "hashtags": ["#SUSFS", "#SUSFS510"],
        }
        gl_json = json.dumps(
            [
                {
                    "id": "cfa08c385724de6a7c172a0e024b69ca3cd92953",
                    "short_id": "cfa08c38",
                    "created_at": "2026-12-13T16:24:32.000+08:00",
                    "title": "kernel & KernelSU: Sync with upstream \U0001f680",
                    "author_name": "simonpunk",
                    "web_url": "https://gitlab.com/simonpunk/susfs4ksu/-/commit/cfa08c38",
                }
            ]
        ).encode("utf-8")
        gl_posts = nf.fetch_gitlab_commit_posts(gl_feed, raw_getter=lambda u, headers=None: gl_json)
        self.assertEqual(len(gl_posts), 1)
        self.assertEqual(gl_posts[0].item_id, "gl:gki-android12-5.10:cfa08c38")
        self.assertNotRegex(gl_posts[0].text, EMOJI_RE)
        self.assertIn("<b>SUSFS 5.10 Update</b>", gl_posts[0].text)
        self.assertIn("Branch: <code>gki-android12-5.10</code>", gl_posts[0].text)
        self.assertIn("kernel &amp; KernelSU: Sync with upstream", gl_posts[0].text)

        asb_feed = {
            "id": "android-security",
            "type": "asb",
            "url": "https://source.android.com/docs/security/bulletin/asb-overview",
            "title": "Android Security Bulletin",
            "enabled": True,
            "hashtags": ["#AndroidSecurity", "#ASB"],
        }
        asb_html = (
            '<a href="/docs/security/bulletin/2026/2026-12-01">Dec</a>'
            '<a href="/docs/security/bulletin/2025-11-01">Nov</a>'
        ).encode("utf-8")
        asb_posts = nf.fetch_asb_posts(asb_feed, raw_getter=lambda u, headers=None: asb_html)
        self.assertEqual(len(asb_posts), 2)
        self.assertEqual(asb_posts[0].item_id, "asb:2026-12-01")
        self.assertIn("December 2026 Android Security Bulletin", asb_posts[0].text)
        self.assertIn("https://source.android.com/docs/security/bulletin/2026/2026-12-01", asb_posts[0].text)

    def test_github_commits_adapter_grouping_and_failure_safety(self) -> None:
        feed = {
            "id": "aospa-kernel",
            "type": "github_commits",
            "repo": "aospa-shadedark/android_kernel_xiaomi_sm8450",
            "branch": "calcite",
            "title": "AOSPA Kernel Update",
            "enabled": True,
            "respect_quiet_hours": True,
            "group_commits": True,
            "hashtags": ["#AOSPA", "#Kernel", "#marble"],
            "max_posts_per_run": 1,
        }

        def mk_commit(idx: int, *, date: str = "2026-12-14T10:29:01Z", msg: str = "", use_login_only: bool = False) -> dict[str, Any]:
            sha = f"{idx:010x}" + ("a" * 30)
            author_obj = {"date": date} if use_login_only else {"name": "Adithya <R>", "date": date}
            return {
                "sha": sha,
                "html_url": f"https://github.com/aospa-shadedark/android_kernel_xiaomi_sm8450/commit/{sha}",
                "commit": {
                    "author": author_obj,
                    "committer": {"date": date},
                    "message": msg or f"\nCommit subject #{idx} & <fix> \U0001f525\n\nBody details ignored",
                },
                "author": {"login": "ghostrider_reborn"},
            }

        raw_commits = [
            mk_commit(1, msg="Goodbye in-tree KernelSU \U0001f680 see https://github.com/tekocheng/kernel-builder/issues/1"),
            mk_commit(2, use_login_only=True, msg="build.sh: Tag android12 KMI"),
            {"sha": "not-a-sha", "commit": {"message": "Malformed"}},
        ]
        posts = nf.fetch_github_commit_posts(
            feed,
            getter=lambda u, headers=None: json.dumps(raw_commits).encode("utf-8"),
            self_repo="tekocheng/kernel-builder",
        )
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0].item_id, "gh:calcite:0000000001")
        self.assertNotRegex(posts[0].text, EMOJI_RE)
        self.assertIn("https://github.com/tekocheng/kernel-builder/issues/1", posts[0].text)
        self.assertIn("<b>AOSPA Kernel Update</b>", posts[0].text)
        self.assertIn("Branch: <code>calcite</code>", posts[0].text)
        self.assertIn("Goodbye in-tree KernelSU", posts[0].text)
        self.assertIn("Adithya &lt;R&gt;", posts[0].text)
        self.assertIn("Author: ghostrider_reborn", posts[1].text)

        # Group formatting: 10 commits -> caps at 8 bullets + "... and 2 more commits" + Compare link; 15+ shows "15+ new"; no prev falls back to History.
        many_posts = nf.fetch_github_commit_posts(
            feed,
            getter=lambda u, headers=None: json.dumps([mk_commit(i) for i in range(20, 10, -1)]).encode("utf-8"),
        )
        grp10 = nf.format_github_commits_group_post(
            feed,
            many_posts,
            prev_item_id="gh:calcite:000000000a",
            maybe_more=False,
        )
        self.assertNotRegex(grp10.text, EMOJI_RE)
        self.assertIn("Commits: 10 new", grp10.text)
        self.assertEqual(grp10.text.count("\n- "), 8)
        self.assertIn("... and 2 more commits", grp10.text)
        self.assertIn("https://github.com/aospa-shadedark/android_kernel_xiaomi_sm8450/compare/000000000a...0000000014", grp10.text)

        fifteen_posts = nf.fetch_github_commit_posts(
            feed,
            getter=lambda u, headers=None: json.dumps([mk_commit(i) for i in range(30, 15, -1)]).encode("utf-8"),
        )
        grp15 = nf.format_github_commits_group_post(feed, fifteen_posts, prev_item_id="", maybe_more=True)
        self.assertIn("Commits: 15+ new", grp15.text)
        self.assertIn("History: <a href=\"https://github.com/aospa-shadedark/android_kernel_xiaomi_sm8450/commits/calcite\">", grp15.text)

        # Orchestration lifecycle: cold-start -> 1 new commit -> 4-commit burst -> backfill block -> send-failed preserves unseen -> force_post
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg_path = tmp / "news.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "defaults": {
                            "max_posts_per_run": 2,
                            "auto_directory": False,
                            "quiet_hours": {"enabled": True, "tz_offset_hours": 7, "start_hour": 23, "end_hour": 7},
                        },
                        "feeds": [feed],
                    }
                ),
                encoding="utf-8",
            )
            store = nf.FileStateStore(tmp / "state.json")
            current_commits = [mk_commit(2), mk_commit(1)]
            sent_payloads: list[dict[str, Any]] = []
            fail_tg = {"active": False}

            def api_get(u: str, headers: dict[str, str] | None = None) -> bytes:
                return json.dumps(current_commits).encode("utf-8")

            def tg_post(u: str, p: dict[str, Any]) -> dict[str, Any]:
                if fail_tg["active"]:
                    raise RuntimeError("Telegram unavailable")
                sent_payloads.append(p)
                return {"ok": True, "result": {"message_id": len(sent_payloads)}}

            # 1. Cold start seeds without posting
            r1 = nf.run_news_feed(config_path=cfg_path, state_store=store, bot_token="123:TOK", targets=[("@news", "")], api_getter=api_get, tg_poster=tg_post, post_delay=0)
            self.assertEqual(r1["seeded"], 1)
            self.assertEqual(r1["posted"], 0)
            self.assertEqual(sent_payloads, [])

            # 2. 1 new commit -> single commit post (non-quiet hour 06:00 UTC = 13:00 WIB)
            current_commits = [mk_commit(3), mk_commit(2), mk_commit(1)]
            r2 = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                bot_token="123:TOK",
                targets=[("@news", "")],
                now_utc=dt.datetime(2026, 12, 16, 6, 0, tzinfo=dt.timezone.utc),
                api_getter=api_get,
                tg_poster=tg_post,
                post_delay=0,
            )
            self.assertEqual(r2["posted"], 1)
            self.assertIn("Commit: <a href=", sent_payloads[0]["text"])
            self.assertNotIn("disable_notification", sent_payloads[0])

            # 3. 4-commit burst during quiet hours (17:00 UTC = 00:00 WIB) + an old commit #0 below #1 (must NOT backfill)
            current_commits = [mk_commit(7), mk_commit(6), mk_commit(5), mk_commit(4), mk_commit(3), mk_commit(2), mk_commit(0)]
            r3 = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                bot_token="123:TOK",
                targets=[("@news", "")],
                now_utc=dt.datetime(2026, 12, 16, 17, 0, tzinfo=dt.timezone.utc),
                api_getter=api_get,
                tg_poster=tg_post,
                post_delay=0,
            )
            self.assertEqual(r3["posted"], 1)
            self.assertEqual(len(sent_payloads), 2)
            self.assertIn("Commits: 4 new", sent_payloads[1]["text"])
            self.assertIn("compare/0000000003...0000000007", sent_payloads[1]["text"])
            self.assertNotIn("0000000000", sent_payloads[1]["text"])
            self.assertNotIn("Commit subject #0", sent_payloads[1]["text"])
            self.assertTrue(sent_payloads[1].get("disable_notification"))
            st3 = store.load()["feeds"]["aospa-kernel"]
            self.assertEqual(st3["last_id"], "gh:calcite:0000000007")
            for idx in (4, 5, 6, 7):
                self.assertIn(f"gh:calcite:{idx:010x}", st3["seen_ids"])

            # 4. Delivery failure on new burst must NOT mark overflow commits as seen -> retries cleanly
            current_commits = [mk_commit(9), mk_commit(8), *current_commits]
            fail_tg["active"] = True
            r4 = nf.run_news_feed(config_path=cfg_path, state_store=store, bot_token="123:TOK", targets=[("@news", "")], api_getter=api_get, tg_poster=tg_post, post_delay=0)
            self.assertEqual(r4["failed"], 1)
            st4 = store.load()["feeds"]["aospa-kernel"]
            self.assertNotIn("gh:calcite:0000000008", st4["seen_ids"])
            self.assertNotIn("gh:calcite:0000000009", st4["seen_ids"])

            fail_tg["active"] = False
            r5 = nf.run_news_feed(config_path=cfg_path, state_store=store, bot_token="123:TOK", targets=[("@news", "")], api_getter=api_get, tg_poster=tg_post, post_delay=0)
            self.assertEqual(r5["posted"], 1)
            self.assertIn("Commits: 2 new", sent_payloads[2]["text"])

            # 5. force_post sends single newest commit card cleanly
            r6 = nf.run_news_feed(config_path=cfg_path, state_store=store, feed_filter="aospa-kernel", force_post=True, bot_token="123:TOK", targets=[("@news", "")], api_getter=api_get, tg_poster=tg_post, post_delay=0)
            self.assertEqual(r6["posted"], 1)
            self.assertIn("Commit: <a href=", sent_payloads[3]["text"])
            self.assertIn("0000000009", sent_payloads[3]["text"])

    def test_quiet_hours_and_per_feed_topic_routing(self) -> None:
        qh = {"enabled": True, "tz_offset_hours": 7, "start_hour": 23, "end_hour": 7}
        # 17:00 UTC == 00:00 UTC+7 -> inside quiet hours
        self.assertTrue(nf.is_quiet_hours(qh, now_utc=dt.datetime(2026, 12, 16, 17, 0, tzinfo=dt.timezone.utc)))
        # 06:00 UTC == 13:00 UTC+7 -> outside quiet hours
        self.assertFalse(nf.is_quiet_hours(qh, now_utc=dt.datetime(2026, 12, 16, 6, 0, tzinfo=dt.timezone.utc)))
        self.assertFalse(nf.is_quiet_hours({"enabled": False, "start_hour": 23, "end_hour": 7}))
        self.assertEqual(nf.apply_feed_topic([("-1001", "10")], "99"), [("-1001", "99")])
        self.assertEqual(nf.apply_feed_topic([("-1001", "10")], ""), [("-1001", "10")])

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg_path = tmp / "news.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "defaults": {"max_posts_per_run": 2, "auto_directory": False, "quiet_hours": qh},
                        "feeds": [
                            {"id": "kernelsu", "type": "github_release", "repo": "tiann/KernelSU", "title": "KernelSU Update", "enabled": True, "topic_id": "88", "hashtags": ["#KernelSU"]},
                            {"id": "phoronix-linux", "type": "rss", "url": "https://www.phoronix.com/rss.php", "title": "Phoronix", "enabled": True, "respect_quiet_hours": True, "topic_id": "99", "hashtags": ["#Phoronix"], "include_keywords": ["kernel"]},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            store = nf.FileStateStore(tmp / "state.json")
            store.save({"v": 1, "feeds": {"kernelsu": {"seen_ids": ["rel:old"]}, "phoronix-linux": {"seen_ids": ["rss:old"]}}})

            sent_payloads: list[dict[str, Any]] = []
            res = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                bot_token="123:TOK",
                targets=[("@chan", "5")],
                now_utc=dt.datetime(2026, 12, 16, 17, 0, tzinfo=dt.timezone.utc),
                api_getter=lambda u, headers=None: json.dumps([{"tag_name": "v3.3.2", "draft": False, "prerelease": False, "published_at": "2026-12-16T00:00:00Z", "html_url": "https://example.org/ksu", "assets": []}]).encode("utf-8"),
                raw_getter=lambda u, headers=None: SAMPLE_PHORONIX_RSS,
                tg_poster=lambda u, p: (sent_payloads.append({"url": u, "payload": p}) or {"ok": True, "result": {"message_id": len(sent_payloads)}}),
                post_delay=0,
            )
            self.assertEqual(res["posted"], 2)
            # First feed (KernelSU, respect_quiet_hours=False): topic_id=88, NOT silent
            self.assertEqual(sent_payloads[0]["payload"].get("message_thread_id"), 88)
            self.assertNotIn("disable_notification", sent_payloads[0]["payload"])
            # Second feed (Phoronix, respect_quiet_hours=True): topic_id=99, silent=True
            self.assertEqual(sent_payloads[1]["payload"].get("message_thread_id"), 99)
            self.assertTrue(sent_payloads[1]["payload"].get("disable_notification"))

    def test_tools_directory_sync_recovery_and_no_unpin_all(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg_path = tmp / "news.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "defaults": {"max_posts_per_run": 2, "auto_directory": True, "directory_title": "Latest APK & Tools Directory"},
                        "feeds": [
                            {"id": "kernelsu", "type": "github_release", "repo": "tiann/KernelSU", "title": "KernelSU Update", "enabled": True, "directory": True, "highlight_apk": True, "hashtags": ["#KernelSU"]},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            store = nf.FileStateStore(tmp / "state.json")
            version = {"tag": "v3.3.2"}
            calls: list[tuple[str, dict[str, Any]]] = []
            fail_edit = {"active": False}

            def api_get(u: str, headers: dict[str, str] | None = None) -> bytes:
                return json.dumps(
                    [
                        {
                            "tag_name": version["tag"],
                            "draft": False,
                            "prerelease": False,
                            "published_at": "2026-12-16T00:00:00Z",
                            "html_url": f"https://github.com/tiann/KernelSU/releases/tag/{version['tag']}",
                            "assets": [
                                {"name": f"KernelSU_{version['tag']}-release.apk", "size": 10 * 1024 * 1024, "browser_download_url": f"https://example.org/{version['tag']}.apk"}
                            ],
                        }
                    ]
                ).encode("utf-8")

            next_mid = {"val": 50}

            def tg_post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
                method = url.rsplit("/", 1)[-1]
                calls.append((method, payload))
                if method == "editMessageText" and fail_edit["active"]:
                    raise RuntimeError("Bad Request: message to edit not found")
                if method == "sendMessage":
                    next_mid["val"] += 1
                    return {"ok": True, "result": {"message_id": next_mid["val"]}}
                return {"ok": True, "result": True}

            # 1. Cold start seeds release AND creates + quietly pins directory (no unpinAll!).
            nf.run_news_feed(config_path=cfg_path, state_store=store, bot_token="123:TOK", targets=[("@chan", "")], api_getter=api_get, tg_poster=tg_post, post_delay=0)
            methods1 = [m for m, _ in calls]
            self.assertEqual(methods1, ["sendMessage", "pinChatMessage"])
            self.assertNotIn("unpinAllChatMessages", methods1)
            self.assertIn("<b>Latest APK &amp; Tools Directory</b>", calls[0][1]["text"])
            self.assertIn("v3.3.2", calls[0][1]["text"])

            # 2. Same version -> 0 Telegram API calls!
            calls.clear()
            nf.run_news_feed(config_path=cfg_path, state_store=store, bot_token="123:TOK", targets=[("@chan", "")], api_getter=api_get, tg_poster=tg_post, post_delay=0)
            self.assertEqual(calls, [])

            # 3. Version bump -> posts new release + edits directory in place without extra pin!
            version["tag"] = "v3.3.3"
            nf.run_news_feed(config_path=cfg_path, state_store=store, bot_token="123:TOK", targets=[("@chan", "")], api_getter=api_get, tg_poster=tg_post, post_delay=0)
            self.assertEqual([m for m, _ in calls], ["sendMessage", "editMessageText"])
            self.assertEqual(calls[1][1]["message_id"], 51)
            self.assertIn("v3.3.3", calls[1][1]["text"])

            # 4. Simulate deleted pinned message + manual repin -> auto-recreates and pins!
            calls.clear()
            fail_edit["active"] = True
            res_repin = nf.run_directory_action(config_path=cfg_path, state_store=store, repin=True, bot_token="123:TOK", targets=[("@chan", "")], api_getter=api_get, tg_poster=tg_post)
            self.assertEqual(res_repin["directory"]["updated"], 1)
            self.assertEqual([m for m, _ in calls], ["editMessageText", "sendMessage", "pinChatMessage"])
            self.assertEqual(store.load()["directory_messages"]["@chan"]["message_id"], 53)

    def test_mute_unmute_and_announce_actions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg_path = self._make_config(tmp)
            store = nf.FileStateStore(tmp / "state.json")

            m1 = nf.run_mute_action(config_path=cfg_path, state_store=store, feed_id="llvm", mute=True)
            self.assertEqual(m1["muted_feeds"], ["llvm"])

            res = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                feed_filter="llvm",
                bot_token="123:TOK",
                targets=[("@news", "")],
                api_getter=lambda u, headers=None: self.fail("muted feed should not be fetched"),
            )
            self.assertEqual(res["rows"][0]["status"], "muted")

            m2 = nf.run_mute_action(config_path=cfg_path, state_store=store, feed_id="llvm", mute=False)
            self.assertEqual(m2["muted_feeds"], [])

            posted: list[dict[str, Any]] = []
            ann = nf.run_announce_action(
                announce_text="Build note \U0001f525 see https://github.com/tekocheng/kernel-builder/releases/tag/r1",
                announce_target="channel",
                announce_silent=True,
                bot_token="123:TOK",
                targets=[("@main", "42")],
                self_repo="tekocheng/kernel-builder",
                tg_poster=lambda u, p: (posted.append(p) or {"ok": True, "result": {"message_id": 1}}),
            )
            self.assertEqual(ann["posted"], 1)
            self.assertNotRegex(posted[0]["text"], EMOJI_RE)
            self.assertIn("https://github.com/tekocheng/kernel-builder/releases/tag/r1", posted[0]["text"])
            self.assertTrue(posted[0]["disable_notification"])
            self.assertEqual(posted[0]["message_thread_id"], 42)
            with self.assertRaisesRegex(ValueError, "empty"):
                nf.run_announce_action(announce_text="\U0001f525", announce_target="news")

    def test_per_page_expansion_never_backfills_and_kernel_org_branch_updates_still_post(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg_path = tmp / "news.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "defaults": {"max_posts_per_run": 2, "auto_directory": False},
                        "feeds": [
                            {"id": "kernelsu", "type": "github_release", "repo": "tiann/KernelSU", "title": "KernelSU Update", "enabled": True, "hashtags": ["#KernelSU"]},
                            {"id": "kernel-org", "type": "rss", "url": "https://www.kernel.org/feeds/kdist.xml", "title": "Linux Kernel Update", "format_style": "kernel_org", "enabled": True, "hashtags": ["#KernelOrg"]},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            store = nf.FileStateStore(tmp / "state.json")
            store.save(
                {
                    "v": 1,
                    "feeds": {
                        "kernelsu": {"seen_ids": ["rel:v3.3.2", "rel:v3.3.1"], "last_id": "rel:v3.3.2"},
                        "kernel-org": {
                            "seen_ids": ["rss:kernel.org,mainline,7.4-rc7,2026-12-13", "rss:kernel.org,longterm,6.6.165,2026-12-14"],
                            "last_id": "rss:kernel.org,mainline,7.4-rc7,2026-12-13",
                        },
                    },
                }
            )

            def mk_rel(tag: str) -> dict[str, Any]:
                return {"tag_name": tag, "draft": False, "prerelease": False, "published_at": "2026-12-16T00:00:00Z", "html_url": f"https://example.org/{tag}", "assets": []}

            korg_xml = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Latest Linux Kernel Versions</title>
  <item>
    <title>7.4-rc7: mainline</title>
    <link>https://www.kernel.org/</link>
    <description>&lt;table&gt;&lt;tr&gt;&lt;th&gt;Version:&lt;/th&gt;&lt;td&gt;7.4-rc7 (mainline)&lt;/td&gt;&lt;/tr&gt;&lt;/table&gt;</description>
    <guid>kernel.org,mainline,7.4-rc7,2026-12-13</guid>
  </item>
  <item>
    <title>6.6.166: longterm</title>
    <link>https://www.kernel.org/</link>
    <description>&lt;table&gt;&lt;tr&gt;&lt;th&gt;Version:&lt;/th&gt;&lt;td&gt;6.6.166 (longterm)&lt;/td&gt;&lt;/tr&gt;&lt;/table&gt;</description>
    <guid>kernel.org,longterm,6.6.166,2026-12-16</guid>
  </item>
</channel></rss>
"""
            # 1. Expanded per_page reveals v3.0.0 & v2.1.2 below already-seen v3.3.2 -> MUST NOT backfill.
            # Meanwhile kernel.org publishes 6.6.166 below unchanged mainline 7.4-rc7 -> MUST post 6.6.166!
            posted: list[str] = []
            res1 = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                bot_token="123:TOK",
                targets=[("@chan", "")],
                api_getter=lambda u, headers=None: json.dumps([mk_rel("v3.3.2"), mk_rel("v3.3.1"), mk_rel("v3.0.0"), mk_rel("v2.1.2")]).encode("utf-8"),
                raw_getter=lambda u, headers=None: korg_xml,
                tg_poster=lambda u, p: (posted.append(p.get("text", "")) or {"ok": True, "result": {"message_id": len(posted)}}),
                post_delay=0,
            )
            self.assertEqual(res1["rows"][0]["status"], "up-to-date")
            self.assertEqual(res1["posted"], 1)
            self.assertEqual(len(posted), 1)
            self.assertIn("6.6.166 (longterm)", posted[0])

            # 2. Genuine new release v3.3.3 above v3.3.2 -> posts ONLY v3.3.3.
            posted.clear()
            res2 = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                feed_filter="kernelsu",
                bot_token="123:TOK",
                targets=[("@chan", "")],
                api_getter=lambda u, headers=None: json.dumps([mk_rel("v3.3.3"), mk_rel("v3.3.2"), mk_rel("v3.3.1"), mk_rel("v3.0.0")]).encode("utf-8"),
                tg_poster=lambda u, p: (posted.append(p.get("text", "")) or {"ok": True, "result": {"message_id": len(posted)}}),
                post_delay=0,
            )
            self.assertEqual(res2["posted"], 1)
            self.assertIn(">v3.3.3<", posted[0])
            self.assertNotIn("v3.0.0", posted[0])


@unittest.skipUnless(NODE is not None, "node is required for Cloudflare bot worker tests")
class TestNewsFeedBotWorker(unittest.TestCase):
    def test_worker_news_commands_callbacks_and_menu(self) -> None:
        worker_url = (ROOT / "bot" / "worker.js").as_uri()
        feeds_json = (ROOT / "config" / "news-feeds.json").read_text(encoding="utf-8")
        feeds_b64 = json.dumps(feeds_json)

        js = f"""
        import {{
          default as worker,
          parseNewsCommand,
          parseAnnounceCommand,
          renderAnnounceConfirm,
          extractAnnounceFromPreviewMessage,
          parseNewsStateFromReleases,
          summarizeNewsState,
          isProtectedInternalTag,
          renderRootMenu,
          OPS_ACTIONS,
          HEALTH_WORKFLOW_NAMES,
        }} from {json.dumps(worker_url)};

        const parsed = {{
          view: parseNewsCommand(''),
          feed: parseNewsCommand('llvm'),
          check: parseNewsCommand('check'),
          checkFeed: parseNewsCommand('check kernelsu'),
          dry: parseNewsCommand('dry'),
          dryFeed: parseNewsCommand('dry phoronix-linux'),
          seed: parseNewsCommand('seed'),
          force: parseNewsCommand('force bakasu'),
          mute: parseNewsCommand('mute phoronix-linux'),
          unmute: parseNewsCommand('unmute phoronix-linux'),
          dir: parseNewsCommand('directory'),
          repin: parseNewsCommand('repin dry'),
          forceMissing: parseNewsCommand('force'),
          bad: parseNewsCommand('oops --bad!'),
          annOk: parseAnnounceCommand('channel --silent Kernel v2 ready \\u{{1F525}}'),
          annSelfAllowed: parseAnnounceCommand('news Check https://github.com/tekocheng/kernel-builder/releases'),
          annEmpty: parseAnnounceCommand('news \\u{{1F525}}'),
        }};
        const annConfirm = renderAnnounceConfirm(parsed.annOk);
        const samplePreviewText = 'Confirm Announcement\\nTarget: channel\\nSound: silent\\n\\nKernel v2 ready';
        const extractedAnn = extractAnnounceFromPreviewMessage({{
          text: samplePreviewText,
          entities: [{{ type: 'pre', offset: samplePreviewText.indexOf('Kernel v2 ready'), length: 'Kernel v2 ready'.length }}],
        }});

        const stateObj = {{
          v: 1,
          updated_at: '2026-12-16T05:00:00Z',
          muted_feeds: ['phoronix-linux'],
          directory_messages: {{ '-100123': {{ message_id: 99, hash: 'abcd', updated_at: '2026-12-16T05:00:00Z' }} }},
          feeds: {{
            llvm: {{
              seen_ids: ['rel:llvmorg-23.1.8'],
              last_id: 'rel:llvmorg-23.1.8',
              last_title: 'LLVM <Script> & Co',
              last_posted_at: '2026-12-15T13:00:00Z',
              last_checked_at: '2026-12-16T05:00:00Z',
              last_error: '',
            }},
          }},
        }};
        const stateBody = 'Internal\\n\\n<!-- telegram-news-state:' + JSON.stringify(stateObj) + ' -->\\n';
        const parsedState = parseNewsStateFromReleases([
          {{ tag_name: 'telegram-news-state', draft: true, body: stateBody }},
        ]);
        const cfgObj = JSON.parse({feeds_b64});
        const overview = summarizeNewsState(parsedState, cfgObj.feeds, 'tekocheng/kernel-builder');
        const detail = summarizeNewsState(parsedState, cfgObj.feeds, 'tekocheng/kernel-builder', 'llvm');

        const calls = [];
        const cfgContentB64 = Buffer.from({feeds_b64}, 'utf8').toString('base64');
        globalThis.fetch = async (url, init) => {{
          const u = String(url);
          const body = init && init.body ? JSON.parse(init.body) : null;
          calls.push({{ url: u, method: (init && init.method) || 'GET', body }});
          if (u.includes('/releases?per_page=100')) {{
            return new Response(JSON.stringify([{{ tag_name: 'telegram-news-state', draft: true, body: stateBody }}]), {{ status: 200 }});
          }}
          if (u.includes('/contents/config/news-feeds.json')) {{
            return new Response(JSON.stringify({{ content: cfgContentB64 }}), {{ status: 200 }});
          }}
          if (u.includes('/dispatches')) {{
            return new Response(null, {{ status: 204 }});
          }}
          return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
        }};

        const env = {{
          TELEGRAM_BOT_TOKEN: '123:TOK',
          TELEGRAM_WEBHOOK_SECRET: 'sec_news',
          ALLOWED_USER_IDS: '777',
          GH_TOKEN: 'ghp_test',
          GH_REPO: 'tekocheng/kernel-builder',
        }};

        async function sendUpdate(payload) {{
          return worker.fetch(new Request('https://w.example/', {{
            method: 'POST',
            headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec_news', 'Content-Type': 'application/json' }},
            body: JSON.stringify(payload),
          }}), env);
        }}

        await sendUpdate({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/help' }} }});
        await sendUpdate({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/news' }} }});
        await sendUpdate({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/news force kernelsu' }} }});
        await sendUpdate({{ callback_query: {{ id: 'c1', from: {{ id: 777 }}, data: 'news:feed:llvm', message: {{ chat: {{ id: 777 }}, message_id: 10 }} }} }});
        await sendUpdate({{ callback_query: {{ id: 'c2', from: {{ id: 777 }}, data: 'news:dry:llvm', message: {{ chat: {{ id: 777 }}, message_id: 10 }} }} }});
        await sendUpdate({{ callback_query: {{ id: 'c3', from: {{ id: 777 }}, data: 'news:mute:phoronix-linux', message: {{ chat: {{ id: 777 }}, message_id: 10 }} }} }});
        await sendUpdate({{ callback_query: {{ id: 'c4', from: {{ id: 777 }}, data: 'news:dir', message: {{ chat: {{ id: 777 }}, message_id: 10 }} }} }});
        await sendUpdate({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/announce channel --silent System back online' }} }});
        const sampleCbPreview = 'Confirm Announcement\\nTarget: channel\\nSound: silent\\n\\nSystem back online';
        await sendUpdate({{ callback_query: {{ id: 'c5', from: {{ id: 777 }}, data: 'ann:go:channel:1', message: {{ chat: {{ id: 777 }}, message_id: 11, text: sampleCbPreview, entities: [{{ type: 'pre', offset: sampleCbPreview.indexOf('System back online'), length: 'System back online'.length }}] }} }} }});
        await sendUpdate({{ callback_query: {{ id: 'c6', from: {{ id: 777 }}, data: 'ann:cancel', message: {{ chat: {{ id: 777 }}, message_id: 12 }} }} }});

        const maxCbLen = Math.max(
          ...overview.reply_markup.inline_keyboard.flat().map((b) => (b.callback_data || '').length),
          ...detail.reply_markup.inline_keyboard.flat().map((b) => (b.callback_data || '').length),
          ...annConfirm.reply_markup.inline_keyboard.flat().map((b) => (b.callback_data || '').length)
        );
        const helpCall = calls.find((c) => c.url.includes('/sendMessage') && c.body && String(c.body.text || '').includes('/news') && String(c.body.text || '').includes('/announce'));

        console.log(JSON.stringify({{
          parsed,
          annConfirm,
          extractedAnn,
          overview,
          detail,
          maxCbLen,
          protectedTag: isProtectedInternalTag('telegram-news-state'),
          rootHasNews: renderRootMenu().reply_markup.inline_keyboard.flat().some((b) => b.callback_data === 'news:view'),
          opsHasNews: OPS_ACTIONS.some((o) => o.id === 'news-check') && OPS_ACTIONS.some((o) => o.id === 'news-dry') && OPS_ACTIONS.some((o) => o.id === 'news-directory'),
          healthHasNews: HEALTH_WORKFLOW_NAMES.includes('Telegram News Feed'),
          helpHasNews: Boolean(helpCall),
          calls,
        }}));
        """
        proc = subprocess.run([NODE, "--input-type=module", "-e", js], capture_output=True, text=True, check=True)
        out = json.loads(proc.stdout)

        self.assertTrue(out["protectedTag"])
        self.assertTrue(out["rootHasNews"])
        self.assertTrue(out["opsHasNews"])
        self.assertTrue(out["healthHasNews"])
        self.assertTrue(out["helpHasNews"])
        self.assertLessEqual(out["maxCbLen"], 64)

        self.assertEqual(out["parsed"]["view"], {"mode": "view", "feedId": ""})
        self.assertEqual(out["parsed"]["feed"], {"mode": "view", "feedId": "llvm"})
        self.assertEqual(out["parsed"]["checkFeed"]["inputs"], {"action": "poll", "feed_id": "kernelsu", "dry_run": "false", "force_post": "false", "seed_only": "false"})
        self.assertEqual(out["parsed"]["dryFeed"]["inputs"]["dry_run"], "true")
        self.assertEqual(out["parsed"]["seed"]["inputs"]["seed_only"], "true")
        self.assertEqual(out["parsed"]["force"]["inputs"]["force_post"], "true")
        self.assertEqual(out["parsed"]["mute"]["inputs"], {"action": "mute", "feed_id": "phoronix-linux", "dry_run": "false", "force_post": "false", "seed_only": "false"})
        self.assertEqual(out["parsed"]["dir"]["inputs"]["action"], "refresh-directory")
        self.assertEqual(out["parsed"]["repin"]["inputs"], {"action": "repin-directory", "feed_id": "", "dry_run": "true", "force_post": "false", "seed_only": "false"})
        self.assertIn("error", out["parsed"]["forceMissing"])
        self.assertIn("error", out["parsed"]["bad"])
        self.assertEqual(out["parsed"]["annOk"], {"target": "channel", "silent": True, "text": "Kernel v2 ready"})
        self.assertEqual(
            out["parsed"]["annSelfAllowed"],
            {"target": "news", "silent": False, "text": "Check https://github.com/tekocheng/kernel-builder/releases"},
        )
        self.assertIn("error", out["parsed"]["annEmpty"])
        self.assertEqual(out["extractedAnn"], "Kernel v2 ready")

        self.assertIn("Telegram News Feed", out["overview"]["text"])
        self.assertIn("Tools Directory: <code>pinned (1 target)</code>", out["overview"]["text"])
        self.assertIn("[muted]", out["overview"]["text"])
        self.assertIn("rel:llvmorg-23.1.8", out["detail"]["text"])
        self.assertIn("LLVM &lt;Script&gt; &amp; Co", out["detail"]["text"])

        dispatches = [c for c in out["calls"] if "/dispatches" in c["url"]]
        self.assertEqual(len(dispatches), 5)
        self.assertEqual(dispatches[0]["body"]["inputs"]["feed_id"], "kernelsu")
        self.assertEqual(dispatches[0]["body"]["inputs"]["force_post"], "true")
        self.assertEqual(dispatches[1]["body"]["inputs"]["feed_id"], "llvm")
        self.assertEqual(dispatches[1]["body"]["inputs"]["dry_run"], "true")
        self.assertEqual(dispatches[2]["body"]["inputs"]["action"], "mute")
        self.assertEqual(dispatches[2]["body"]["inputs"]["feed_id"], "phoronix-linux")
        self.assertEqual(dispatches[3]["body"]["inputs"]["action"], "refresh-directory")
        self.assertEqual(dispatches[4]["body"]["inputs"]["action"], "announce")
        self.assertEqual(dispatches[4]["body"]["inputs"]["announce_target"], "channel")
        self.assertEqual(dispatches[4]["body"]["inputs"]["announce_silent"], "true")
        self.assertEqual(dispatches[4]["body"]["inputs"]["announce_text"], "System back online")

        edits = [c for c in out["calls"] if "/editMessageText" in c["url"]]
        self.assertEqual(len(edits), 3)
        self.assertIn("llvm/llvm-project", edits[0]["body"]["text"])
        self.assertIn("Announcement dispatched", edits[1]["body"]["text"])
        self.assertIn("Announcement cancelled", edits[2]["body"]["text"])

    def test_worker_scheduled_cron_dispatch_dedup_and_pause(self) -> None:
        self.assertTrue((ROOT / "docs" / "news-feed" / "README.md").is_file())
        self.assertTrue((ROOT / "docs" / "news-feed" / "README.id.md").is_file())
        wf_text = (ROOT / ".github" / "workflows" / "news-feed.yml").read_text(encoding="utf-8")
        self.assertIn('cron: "47 */4 * * *"', wf_text)
        self.assertIn("scheduled_trigger:", wf_text)
        self.assertIn("inputs.scheduled_trigger != true", wf_text)

        worker_url = (ROOT / "bot" / "worker.js").as_uri()
        js = f"""
        import worker, {{ handleScheduledCron }} from {json.dumps(worker_url)};

        let runsMode = 'idle';
        const calls = [];
        globalThis.fetch = async (url, init) => {{
          const u = String(url);
          const method = (init && init.method) || 'GET';
          const body = init && init.body ? JSON.parse(init.body) : null;
          calls.push({{ u, method, body }});
          if (u.includes('/workflows/news-feed.yml/runs')) {{
            if (runsMode === 'error') return new Response('err', {{ status: 500 }});
            if (runsMode === 'active') return new Response(JSON.stringify({{ workflow_runs: [{{ id: 1, status: 'in_progress' }}] }}), {{ status: 200 }});
            if (runsMode === 'recent') return new Response(JSON.stringify({{ workflow_runs: [{{ id: 2, status: 'completed', conclusion: 'success', created_at: '2026-12-16T02:10:00Z' }}] }}), {{ status: 200 }});
            return new Response(JSON.stringify({{ workflow_runs: [{{ id: 3, status: 'completed', conclusion: 'success', created_at: '2026-12-16T00:17:00Z' }}] }}), {{ status: 200 }});
          }}
          if (u.includes('/workflows/news-feed.yml/dispatches')) {{
            return new Response(null, {{ status: 204 }});
          }}
          throw new Error('Unexpected fetch ' + u);
        }};

        const nowMs = Date.parse('2026-12-16T02:17:00Z');
        const env = {{ GH_TOKEN: 'ghp_cron', GH_REPO: 'tekocheng/kernel-builder' }};

        const noToken = await handleScheduledCron({{ cron: '17 */2 * * *' }}, {{}}, nowMs);
        const paused = await handleScheduledCron({{ cron: '17 */2 * * *' }}, {{ ...env, NEWS_CRON_ENABLED: 'false' }}, nowMs);

        runsMode = 'active';
        const activeSkip = await handleScheduledCron({{ cron: '17 */2 * * *' }}, env, nowMs);

        runsMode = 'recent';
        const recentSkip = await handleScheduledCron({{ cron: '17 */2 * * *' }}, env, nowMs);

        runsMode = 'idle';
        const normalRun = await handleScheduledCron({{ cron: '17 */2 * * *' }}, env, nowMs);

        runsMode = 'error';
        const failOpen = await handleScheduledCron({{ cron: '17 */2 * * *' }}, env, nowMs);

        runsMode = 'idle';
        const waited = [];
        await worker.scheduled({{ cron: '17 */2 * * *' }}, env, {{ waitUntil(p) {{ waited.push(p); }} }});
        await Promise.all(waited);

        const dispatches = calls.filter((c) => c.u.includes('/dispatches'));
        console.log(JSON.stringify({{
          noToken,
          paused,
          activeSkip,
          recentSkip,
          normalRun,
          failOpen,
          waitedCount: waited.length,
          dispatches,
        }}));
        """
        proc = subprocess.run([NODE, "--input-type=module", "-e", js], capture_output=True, text=True, check=True)
        out = json.loads(proc.stdout)

        self.assertFalse(out["noToken"]["ok"])
        self.assertTrue(out["noToken"]["skipped"])
        self.assertEqual(out["noToken"]["reason"], "missing GH_TOKEN")

        self.assertTrue(out["paused"]["ok"])
        self.assertTrue(out["paused"]["skipped"])
        self.assertEqual(out["paused"]["reason"], "NEWS_CRON_ENABLED=false")

        self.assertTrue(out["activeSkip"]["skipped"])
        self.assertEqual(out["activeSkip"]["reason"], "run already active")

        self.assertTrue(out["recentSkip"]["skipped"])
        self.assertEqual(out["recentSkip"]["reason"], "recent run within 15m")

        self.assertTrue(out["normalRun"]["ok"])
        self.assertFalse(out["normalRun"]["skipped"])
        self.assertTrue(out["failOpen"]["ok"])
        self.assertFalse(out["failOpen"]["skipped"])
        self.assertEqual(out["waitedCount"], 1)

        # normalRun + failOpen + worker.scheduled => 3 dispatches total
        self.assertEqual(len(out["dispatches"]), 3)
        for d in out["dispatches"]:
            self.assertEqual(d["method"], "POST")
            self.assertEqual(
                d["body"]["inputs"],
                {
                    "action": "poll",
                    "feed_id": "",
                    "dry_run": "false",
                    "force_post": "false",
                    "seed_only": "false",
                    "scheduled_trigger": "true",
                },
            )

    def test_error_threshold_alert_admin_build_actions_and_worker_cron_alerts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg_path = tmp / "news.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "defaults": {"max_posts_per_run": 1, "auto_directory": False},
                        "feeds": [
                            {
                                "id": "aospa-kernel",
                                "type": "github_commits",
                                "repo": "aospa-shadedark/android_kernel_xiaomi_sm8450",
                                "branch": "calcite",
                                "title": "AOSPA Kernel Update",
                                "enabled": True,
                                "group_commits": True,
                                "hashtags": ["#AOSPA"],
                                "admin_build_actions": ["build-aospa", "build-aospa-lkm", "preflight-aospa"],
                            },
                            {
                                "id": "aospa-modules",
                                "type": "github_commits",
                                "repo": "aospa-shadedark/android_kernel_xiaomi_sm8450-modules",
                                "branch": "calcite",
                                "title": "AOSPA Modules Update",
                                "enabled": True,
                                "group_commits": True,
                                "hashtags": ["#AOSPA"],
                                "admin_build_actions": ["build-aospa", "build-aospa-lkm"],
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            store = nf.FileStateStore(tmp / "state.json")
            store.save(
                {
                    "v": 1,
                    "feeds": {
                        "aospa-kernel": {"seen_ids": ["gh:calcite:old001"]},
                        "aospa-modules": {"seen_ids": ["gh:calcite:oldmod1"]},
                    },
                }
            )

            fail_mode = {"fail": True}
            sent_payloads: list[dict[str, Any]] = []

            def api_get(url: str, headers=None) -> bytes:
                if fail_mode["fail"]:
                    raise RuntimeError("simulated upstream 503")
                if "sm8450-modules" in url:
                    return json.dumps(
                        [
                            {
                                "sha": "b2c3d4e5f6071234",
                                "commit": {
                                    "message": "techpack: sync audio",
                                    "author": {"name": "dev", "date": "2026-12-16T01:00:00Z"},
                                },
                                "html_url": "https://github.com/aospa-shadedark/android_kernel_xiaomi_sm8450-modules/commit/b2c3d4e5f6",
                            }
                        ]
                    ).encode("utf-8")
                return json.dumps(
                    [
                        {
                            "sha": "a1b2c3d4e5f60123",
                            "commit": {
                                "message": "defconfig: update calcite",
                                "author": {"name": "dev", "date": "2026-12-16T01:05:00Z"},
                            },
                            "html_url": "https://github.com/aospa-shadedark/android_kernel_xiaomi_sm8450/commit/a1b2c3d4e5",
                        }
                    ]
                ).encode("utf-8")

            def tg_post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
                sent_payloads.append({"url": url, "payload": payload})
                return {"ok": True, "result": {"message_id": len(sent_payloads)}}

            # Runs 1 & 2 fail below threshold (3): no Admin DM yet.
            for expected_err_cnt in (1, 2):
                r = nf.run_news_feed(
                    config_path=cfg_path,
                    state_store=store,
                    feed_filter="aospa-kernel",
                    bot_token="123:TOK",
                    targets=[("@chan", "")],
                    admin_chat_id="99999",
                    error_alert_threshold=3,
                    api_getter=api_get,
                    tg_poster=tg_post,
                    post_delay=0,
                )
                self.assertEqual(r["error_alerts"], [])
                self.assertEqual(store.load()["feeds"]["aospa-kernel"]["consecutive_errors"], expected_err_cnt)

            self.assertEqual([p for p in sent_payloads if str(p["payload"].get("chat_id")) == "99999"], [])

            # Run 3 hits threshold=3: sends 1x Admin DM.
            r3 = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                feed_filter="aospa-kernel",
                bot_token="123:TOK",
                targets=[("@chan", "")],
                admin_chat_id="99999",
                error_alert_threshold=3,
                api_getter=api_get,
                tg_poster=tg_post,
                post_delay=0,
            )
            self.assertEqual(len(r3["error_alerts"]), 1)
            dm_errs = [p for p in sent_payloads if str(p["payload"].get("chat_id")) == "99999"]
            self.assertEqual(len(dm_errs), 1)
            self.assertIn("aospa-kernel", dm_errs[0]["payload"]["text"])
            self.assertIsNone(EMOJI_RE.search(dm_errs[0]["payload"]["text"]))

            # Run 4 continues failing while already alerted: no duplicate DM.
            r4 = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                feed_filter="aospa-kernel",
                bot_token="123:TOK",
                targets=[("@chan", "")],
                admin_chat_id="99999",
                error_alert_threshold=3,
                api_getter=api_get,
                tg_poster=tg_post,
                post_delay=0,
            )
            self.assertEqual(r4["error_alerts"], [])
            dm_errs_after = [p for p in sent_payloads if str(p["payload"].get("chat_id")) == "99999"]
            self.assertEqual(len(dm_errs_after), 1)

            # Run 5 recovers both feeds: resets consecutive_errors and sends ONE combined Admin build-action DM.
            sent_payloads.clear()
            fail_mode["fail"] = False
            r5 = nf.run_news_feed(
                config_path=cfg_path,
                state_store=store,
                bot_token="123:TOK",
                targets=[("@chan", "")],
                admin_chat_id="99999",
                error_alert_threshold=3,
                api_getter=api_get,
                tg_poster=tg_post,
                post_delay=0,
            )
            self.assertTrue(r5["admin_action_sent"])
            recovered_state = store.load()["feeds"]["aospa-kernel"]
            self.assertEqual(recovered_state["consecutive_errors"], 0)
            self.assertFalse(recovered_state["error_alerted"])

            admin_dms = [p["payload"] for p in sent_payloads if str(p.get("payload", {}).get("chat_id")) == "99999"]
            self.assertEqual(len(admin_dms), 1)
            self.assertIsNone(EMOJI_RE.search(admin_dms[0]["text"]))
            btns = [btn for row in admin_dms[0]["reply_markup"]["inline_keyboard"] for btn in row]
            cbs = [b["callback_data"] for b in btns]
            self.assertEqual(len(cbs), len(set(cbs)), f"Expected deduplicated callback buttons: {cbs}")
            for cb in cbs:
                self.assertLessEqual(len(cb.encode("utf-8")), 64)
            self.assertIn("preset:ask:aospa-daily", cbs)
            self.assertIn("lkm:go:calcite:latest", cbs)
            self.assertIn("cl:pf:aospa-shadedark", cbs)

        if NODE:
            cfg = json.loads((ROOT / "config" / "news-feeds.json").read_text(encoding="utf-8"))
            node_out = subprocess.run(
                [
                    NODE,
                    "--input-type=module",
                    "-e",
                    f"""
                    import {{ summarizeNewsState, handleScheduledCron }} from './bot/worker.js';
                    const feeds = {json.dumps(cfg['feeds'])};
                    const diagView = summarizeNewsState(null, feeds, 'tekocheng/kernel-builder', '', {{ stateFound: false, releaseCount: 5 }});

                    const calls = [];
                    globalThis.fetch = async (url, init) => {{
                      const body = init && init.body ? JSON.parse(init.body) : null;
                      calls.push({{ url: String(url), method: (init && init.method) || 'GET', body }});
                      if (String(url).includes('/actions/workflows/news-feed.yml/runs')) {{
                        return new Response(JSON.stringify({{ workflow_runs: [] }}), {{
                          status: 200,
                          headers: {{ 'github-authentication-token-expiration': '2026-12-22 02:17:00 UTC' }},
                        }});
                      }}
                      if (String(url).includes('/dispatches')) {{
                        return new Response('Forbidden', {{ status: 403 }});
                      }}
                      return new Response(JSON.stringify({{ ok: true, result: {{ message_id: 1 }} }}), {{ status: 200 }});
                    }};
                    const nowMs = Date.parse('2026-12-16T02:17:00Z');
                    const cronRes = await handleScheduledCron(
                      {{ cron: '17 */2 * * *' }},
                      {{ TELEGRAM_BOT_TOKEN: '123:TOK', ALLOWED_USER_IDS: '777', GH_TOKEN: 'ghp_x', GH_REPO: 'tekocheng/kernel-builder' }},
                      nowMs
                    );
                    console.log(JSON.stringify({{ diagView, cronRes, calls }}));
                    """,
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=True,
            )
            parsed = json.loads(node_out.stdout)
            self.assertIn("draft state hidden", parsed["diagView"]["text"])
            self.assertFalse(parsed["cronRes"]["ok"])
            tg_msgs = [c["body"]["text"] for c in parsed["calls"] if "/sendMessage" in c["url"]]
            self.assertEqual(len(tg_msgs), 2)
            self.assertTrue(any("Token Expiry Alert" in m for m in tg_msgs))
            self.assertTrue(any("Worker Cron dispatch failed" in m for m in tg_msgs))


if __name__ == "__main__":
    unittest.main()
