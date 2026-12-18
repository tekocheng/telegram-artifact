"""Unit tests for KerneLab Admin-first -> Promote to Public workflow & bot handlers."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import promote_kernelab as pk  # noqa: E402
import validate as validate_mod  # noqa: E402

NODE = shutil.which("node")


class TestPromoteKerneLabScript(unittest.TestCase):
    def test_validate_tag_and_repo(self) -> None:
        self.assertEqual(pk.validate_tag(""), "latest")
        self.assertEqual(pk.validate_tag("latest"), "latest")
        self.assertEqual(pk.validate_tag("v1.0.1"), "v1.0.1")
        self.assertEqual(pk.validate_tag("1.0.1-rc.1"), "1.0.1-rc.1")
        with self.assertRaises(ValueError):
            pk.validate_tag("../etc/passwd")
        with self.assertRaises(ValueError):
            pk.validate_tag("v1.0.1;rm -rf /")
        self.assertEqual(pk.DEFAULT_APP_REPO, "tekocheng/kernelab-releases")
        self.assertEqual(pk.validate_repo(""), "tekocheng/kernelab-releases")
        self.assertEqual(pk.validate_repo("tekocheng/kernelab-releases"), "tekocheng/kernelab-releases")
        with self.assertRaisesRegex(ValueError, "private source repository"):
            pk.validate_repo("tekocheng/kernelab")
        with self.assertRaisesRegex(ValueError, "private source repository"):
            pk.validate_repo("Tekocheng/KerneLab")
        with self.assertRaisesRegex(ValueError, "private source repository"):
            pk.validate_repo("tekocheng/kernelab.git")
        with self.assertRaisesRegex(ValueError, "private source repository"):
            pk.validate_repo("TEKOCHENG/KERNELAB.GIT")
        with self.assertRaises(ValueError):
            pk.validate_repo("bad repo/name")

    def test_resolve_default_app_repo_precedence(self) -> None:
        self.assertEqual(pk.resolve_default_app_repo({}), "tekocheng/kernelab-releases")
        self.assertEqual(
            pk.resolve_default_app_repo({"KERNELAB_REPO": "tekocheng/custom-releases"}),
            "tekocheng/custom-releases",
        )
        self.assertEqual(
            pk.resolve_default_app_repo(
                {
                    "KERNELAB_RELEASE_REPO": "tekocheng/kernelab-releases",
                    "KERNELAB_REPO": "tekocheng/kernelab",
                }
            ),
            "tekocheng/kernelab-releases",
        )
        self.assertEqual(
            pk.resolve_default_app_repo(
                {
                    "KERNELAB_RELEASE_REPO": "   ",
                    "KERNELAB_REPO": "tekocheng/fallback-releases",
                }
            ),
            "tekocheng/fallback-releases",
        )

    def test_parse_sha256sums_and_compute(self) -> None:
        sha = "a" * 64
        text = f"{sha.upper()}  *KerneLab-v1.0.1.apk\n"
        self.assertEqual(pk.parse_sha256sums(text, "KerneLab-v1.0.1.apk"), sha)
        self.assertEqual(pk.parse_sha256sums(text, "other.apk"), "")

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sample.apk"
            p.write_bytes(b"kernelab-signed-apk")
            expected = hashlib.sha256(b"kernelab-signed-apk").hexdigest()
            self.assertEqual(pk.compute_file_sha256(p), expected)

    def test_extract_highlights_skips_boilerplate_and_emojis(self) -> None:
        body = (
            "## KerneLab Android v1.0.1\n\n"
            "- Native Kotlin + Jetpack Compose + Rust Engine\n"
            "- Signing mode: `release-keystore`\n\n"
            "### Changes since `v1.0.0`\n"
            "- **feat(v1.0.1): harden stability (357e519)**\n"
            "  - \U0001F680 Resize adaptive launcher icon to 40dp safe-zone geometry\n"
            "  - Add `vbmeta` partition flashing with AVB0 validation\n"
            "  - Fix self-updater CI-to-stable upgrade detection\n"
            "  - Eliminate Top Processes RAM spike\n"
            "  - Extra 5th bullet ignored by max_items\n\n"
            "### SHA-256\n"
            "```text\n"
            "1a19d581cace7eaeaabff1cf636f81cb31a376de917ad4df6c1cf507d87eba2e  KerneLab-v1.0.1.apk\n"
            "```\n"
        )
        items = pk.extract_release_highlights(body, max_items=4)
        self.assertEqual(len(items), 4)
        self.assertEqual(items[0], "Resize adaptive launcher icon to 40dp safe-zone geometry")
        self.assertEqual(items[1], "Add vbmeta partition flashing with AVB0 validation")
        for line in items:
            self.assertIsNone(pk.EMOJI_RE.search(line))

    def test_build_public_caption_escapes_html_and_respects_1024_limit(self) -> None:
        long_items = [f"Fix <kernel> & subsystem item #{i} " + ("x" * 120) for i in range(12)]
        cap = pk.build_public_caption(
            tag="v1.0.1",
            apk_name="KerneLab-v1.0.1.apk",
            size_bytes=3_143_670,
            sha256_hex="1" * 64,
            highlights=long_items,
            note="Tested on marble <AOSPA> \U0001F525",
            max_chars=1000,
        )
        self.assertIn("<b>KerneLab v1.0.1</b>", cap)
        self.assertIn("KerneLab-v1.0.1.apk", cap)
        self.assertIn("3.00 MiB", cap)
        self.assertIn("&lt;AOSPA&gt;", cap)
        self.assertIn("Free Core + Optional Pro", cap)
        self.assertNotIn("GNU GPL-3.0", cap)
        self.assertNotIn("\U0001F525", cap)
        self.assertLessEqual(pk._rendered_caption_len(cap), 1000)

    def test_reply_markup_has_public_links_only(self) -> None:
        markup = pk.build_public_reply_markup("tekocheng/kernelab-releases", "v1.0.1")
        row = markup["inline_keyboard"][0]
        labels = [b["text"] for b in row]
        self.assertEqual(labels, ["Releases", "Web Hub"])
        self.assertEqual(row[0]["url"], "https://github.com/tekocheng/kernelab-releases/releases/tag/v1.0.1")
        self.assertEqual(row[1]["url"], pk.DEFAULT_HUB_URL)
        self.assertNotIn("Source", labels)
        self.assertNotIn("Run Logs", labels)
        with self.assertRaisesRegex(ValueError, "private source repository"):
            pk.build_public_reply_markup("tekocheng/kernelab", "v1.0.1")

    def test_promote_rejects_private_source_repo_before_network(self) -> None:
        with mock.patch.object(pk, "fetch_kernelab_release") as fetch_mock, \
             mock.patch.object(pk, "telegram_post") as tg_mock:
            with self.assertRaisesRegex(ValueError, "private source repository"):
                pk.promote_kernelab_release(
                    app_repo="tekocheng/kernelab",
                    tag="v1.2.0",
                    bot_token="123456:secret",
                    public_chat_id="-1001234567890",
                    dry_run=True,
                )
            fetch_mock.assert_not_called()
            tg_mock.assert_not_called()

    def test_fetch_release_retries_unauthenticated_on_401_403_404(self) -> None:
        for status_code in (401, 403, 404):
            calls: list[tuple[str, str]] = []

            def fake_get(url: str, token: str = "", **kwargs):
                calls.append((url, token))
                if token:
                    raise urllib.error.HTTPError(url, status_code, "Auth/Scope Error", {}, None)
                return {"tag_name": "v1.2.0", "assets": []}

            with mock.patch.object(pk, "http_get_json", side_effect=fake_get):
                rel = pk.fetch_kernelab_release("tekocheng/kernelab-releases", "v1.2.0", gh_token="ghs_scoped")
            self.assertEqual(rel["tag_name"], "v1.2.0")
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][1], "ghs_scoped")
            self.assertEqual(calls[1][1], "")

        # Do not retry unauthenticated if no token was sent or if server returns 500.
        def fake_500(url: str, token: str = "", **kwargs):
            raise urllib.error.HTTPError(url, 500, "Server Error", {}, None)

        with mock.patch.object(pk, "http_get_json", side_effect=fake_500) as m500:
            with self.assertRaises(urllib.error.HTTPError):
                pk.fetch_kernelab_release("tekocheng/kernelab-releases", "latest", gh_token="ghs_scoped")
            self.assertEqual(m500.call_count, 1)

        with mock.patch.object(pk, "http_get_json") as private_mock:
            with self.assertRaisesRegex(ValueError, "private source repository"):
                pk.fetch_kernelab_release("tekocheng/kernelab", "latest", gh_token="ghs_scoped")
            private_mock.assert_not_called()

        # Whitespace-only token must be normalized to empty (no bogus Authorization header or retry).
        ws_calls: list[str] = []

        def fake_ws_get(url: str, token: str = "", **kwargs):
            ws_calls.append(token)
            return {"tag_name": "v1.2.0", "assets": []}

        with mock.patch.object(pk, "http_get_json", side_effect=fake_ws_get):
            rel = pk.fetch_kernelab_release("tekocheng/kernelab-releases", "v1.2.0", gh_token="   ")
        self.assertEqual(rel["tag_name"], "v1.2.0")
        self.assertEqual(ws_calls, [""])

    def test_promote_workflow_targets_public_release_repo(self) -> None:
        wf_txt = (ROOT / ".github" / "workflows" / "promote-kernelab.yml").read_text(encoding="utf-8")
        self.assertIn("KERNELAB_RELEASE_REPO", wf_txt)
        self.assertIn("tekocheng/kernelab-releases", wf_txt)
        self.assertNotIn("'tekocheng/kernelab'", wf_txt)

    def test_promote_refuses_sha256_mismatch(self) -> None:
        fake_apk = b"corrupted-apk-bytes"
        wrong_sha = "f" * 64
        rel = {
            "tag_name": "v1.0.1",
            "draft": False,
            "body": "### Changes\n  - Add vbmeta flashing",
            "assets": [
                {"name": "KerneLab-v1.0.1.apk", "browser_download_url": "https://example.invalid/app.apk"},
                {"name": "SHA256SUMS.txt", "browser_download_url": "https://example.invalid/SHA256SUMS.txt"},
            ],
        }

        def fake_dl(url: str, dest: Path, token: str = "") -> None:
            if url.endswith("SHA256SUMS.txt"):
                dest.write_text(f"{wrong_sha}  KerneLab-v1.0.1.apk\n", encoding="utf-8")
            else:
                dest.write_bytes(fake_apk)

        with mock.patch.object(pk, "fetch_kernelab_release", return_value=rel), \
             mock.patch.object(pk, "http_download_file", side_effect=fake_dl), \
             mock.patch.object(pk, "telegram_post") as tg_mock:
            with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                pk.promote_kernelab_release(
                    app_repo="tekocheng/kernelab-releases",
                    tag="v1.0.1",
                    bot_token="123456:secret",
                    public_chat_id="-1001234567890",
                    dry_run=False,
                )
            tg_mock.assert_not_called()

    def test_promote_happy_path_verifies_and_uploads(self) -> None:
        fake_apk = b"authentic-signed-kernelab-v1.0.1-apk"
        good_sha = hashlib.sha256(fake_apk).hexdigest()
        rel = {
            "tag_name": "v1.0.1",
            "draft": False,
            "body": "### Changes since `v1.0.0`\n  - Resize icon to 40dp safe-zone\n  - Add vbmeta flashing\n",
            "assets": [
                {"name": "KerneLab-v1.0.1.apk", "browser_download_url": "https://example.invalid/app.apk"},
                {"name": "SHA256SUMS.txt", "browser_download_url": "https://example.invalid/SHA256SUMS.txt"},
            ],
        }

        def fake_dl(url: str, dest: Path, token: str = "") -> None:
            if url.endswith("SHA256SUMS.txt"):
                dest.write_text(f"{good_sha}  KerneLab-v1.0.1.apk\n", encoding="utf-8")
            else:
                dest.write_bytes(fake_apk)

        calls: list[tuple[str, str]] = []

        def fake_tg(bot_token: str, method: str, data: bytes, content_type: str, **kwargs):
            calls.append((method, content_type))
            if method == "sendDocument":
                return {"ok": True, "result": {"message_id": 777, "chat": {"id": -1001234567890, "username": "mychan"}}}
            return {"ok": True, "result": {"message_id": 778}}

        with mock.patch.object(pk, "fetch_kernelab_release", return_value=rel), \
             mock.patch.object(pk, "http_download_file", side_effect=fake_dl), \
             mock.patch.object(pk, "telegram_post", side_effect=fake_tg):
            res = pk.promote_kernelab_release(
                app_repo="tekocheng/kernelab-releases",
                tag="v1.0.1",
                bot_token="123456:secret",
                public_chat_id="-1001234567890",
                admin_chat_id="999888777",
                dry_run=False,
            )

        self.assertEqual(res["sha256"], good_sha)
        self.assertEqual(res["channel_message_id"], 777)
        self.assertEqual(res["channel_link"], "https://t.me/mychan/777")
        self.assertEqual([c[0] for c in calls], ["sendDocument", "sendMessage"])
        self.assertTrue(calls[0][1].startswith("multipart/form-data; boundary="))

    def test_promote_multi_target_and_topic_validation(self) -> None:
        self.assertEqual(
            pk.parse_validated_telegram_targets("-100111:10, -100222, -100111:10", "5"),
            [("-100111", "10"), ("-100222", "5")],
        )
        with self.assertRaises(ValueError):
            pk.parse_validated_telegram_targets("-100111", "notanumber")
        with self.assertRaises(ValueError):
            pk.parse_validated_telegram_targets("-100111:abc", "")

        fake_apk = b"multi-target-signed-kernelab-apk"
        good_sha = hashlib.sha256(fake_apk).hexdigest()
        rel = {
            "tag_name": "v1.2.0",
            "draft": False,
            "body": "### Changes\n  - Support multi-target promotion\n",
            "assets": [
                {"name": "KerneLab-v1.2.0-debug.apk", "browser_download_url": "https://example.invalid/debug.apk"},
                {"name": "KerneLab-v1.2.0-signed-release.apk", "browser_download_url": "https://example.invalid/app.apk"},
                {"name": "SHA256SUMS.txt", "browser_download_url": "https://example.invalid/SHA256SUMS.txt"},
            ],
        }

        def fake_dl(url: str, dest: Path, token: str = "") -> None:
            if url.endswith("SHA256SUMS.txt"):
                dest.write_text(f"{good_sha}  KerneLab-v1.2.0-signed-release.apk\n", encoding="utf-8")
            else:
                dest.write_bytes(fake_apk)

        doc_uploads: list[bytes] = []
        admin_msgs: list[dict] = []
        msg_seq = {"n": 100}

        def fake_tg(bot_token: str, method: str, data: bytes, content_type: str, **kwargs):
            msg_seq["n"] += 1
            if method == "sendDocument":
                doc_uploads.append(data)
                return {
                    "ok": True,
                    "result": {
                        "message_id": msg_seq["n"],
                        "chat": {"id": -100111 if len(doc_uploads) == 1 else -100222},
                    },
                }
            admin_msgs.append(json.loads(data.decode("utf-8")))
            return {"ok": True, "result": {"message_id": msg_seq["n"]}}

        with mock.patch.object(pk, "fetch_kernelab_release", return_value=rel), \
             mock.patch.object(pk, "http_download_file", side_effect=fake_dl), \
             mock.patch.object(pk, "telegram_post", side_effect=fake_tg):
            res = pk.promote_kernelab_release(
                app_repo="tekocheng/kernelab-releases",
                tag="v1.2.0",
                bot_token="123456:secret",
                public_chat_id="-100111:10, -100222",
                topic_id="5",
                admin_chat_id="999888:77, -100222:5",
                dry_run=False,
            )

        self.assertEqual(res["apk_name"], "KerneLab-v1.2.0-signed-release.apk")
        self.assertEqual(len(res["channel_posts"]), 2)
        self.assertEqual(res["channel_posts"][0]["chat_id"], "-100111")
        self.assertEqual(res["channel_posts"][0]["topic_id"], "10")
        self.assertEqual(res["channel_posts"][1]["chat_id"], "-100222")
        self.assertEqual(res["channel_posts"][1]["topic_id"], "5")
        self.assertEqual(len(doc_uploads), 2)
        self.assertIn(b'name="message_thread_id"\r\n\r\n10\r\n', doc_uploads[0])
        self.assertIn(b'name="message_thread_id"\r\n\r\n5\r\n', doc_uploads[1])
        # Duplicate admin target matching public target (-100222:5) is skipped; only 999888:77 gets admin DM.
        self.assertEqual(len(admin_msgs), 1)
        self.assertEqual(admin_msgs[0]["chat_id"], "999888")
        self.assertEqual(admin_msgs[0]["message_thread_id"], 77)

    def test_promote_idempotency_state_file_and_force_repost(self) -> None:
        fake_apk = b"idempotent-signed-kernelab-apk"
        good_sha = hashlib.sha256(fake_apk).hexdigest()
        rel = {
            "tag_name": "v1.3.0",
            "draft": False,
            "body": "### Changes\n  - Idempotent release test\n",
            "assets": [
                {"name": "KerneLab-v1.3.0.apk", "browser_download_url": "https://example.invalid/app.apk"},
                {"name": "SHA256SUMS.txt", "browser_download_url": "https://example.invalid/SHA256SUMS.txt"},
            ],
        }

        def fake_dl(url: str, dest: Path, token: str = "") -> None:
            if url.endswith("SHA256SUMS.txt"):
                dest.write_text(f"{good_sha}  KerneLab-v1.3.0.apk\n", encoding="utf-8")
            else:
                dest.write_bytes(fake_apk)

        calls: list[str] = []

        def fake_tg(bot_token: str, method: str, data: bytes, content_type: str, **kwargs):
            calls.append(method)
            return {
                "ok": True,
                "result": {"message_id": 500 + len(calls), "chat": {"id": -1001234567890, "username": "mychan"}},
            }

        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(pk, "fetch_kernelab_release", return_value=rel), \
             mock.patch.object(pk, "http_download_file", side_effect=fake_dl), \
             mock.patch.object(pk, "telegram_post", side_effect=fake_tg):
            state_path = Path(td) / "promote-state.json"

            # 1) First promotion uploads and records state.
            r1 = pk.promote_kernelab_release(
                app_repo="tekocheng/kernelab-releases",
                tag="v1.3.0",
                bot_token="123456:secret",
                public_chat_id="-1001234567890",
                state_file=state_path,
                dry_run=False,
            )
            self.assertFalse(r1["skipped_duplicate"])
            self.assertEqual(r1["channel_message_id"], 501)
            self.assertEqual(calls, ["sendDocument"])
            self.assertTrue(state_path.is_file())

            # 2) Second promotion with same (repo, tag, sha256) skips cleanly with zero Telegram calls.
            r2 = pk.promote_kernelab_release(
                app_repo="tekocheng/kernelab-releases",
                tag="v1.3.0",
                bot_token="123456:secret",
                public_chat_id="-1001234567890",
                state_file=state_path,
                dry_run=False,
            )
            self.assertTrue(r2["skipped_duplicate"])
            self.assertEqual(r2["channel_message_id"], 501)
            self.assertEqual(r2["channel_link"], "https://t.me/mychan/501")
            self.assertEqual(calls, ["sendDocument"])

            # 3) Explicit force=True overrides idempotency and re-uploads.
            r3 = pk.promote_kernelab_release(
                app_repo="tekocheng/kernelab-releases",
                tag="v1.3.0",
                bot_token="123456:secret",
                public_chat_id="-1001234567890",
                state_file=state_path,
                force=True,
                dry_run=False,
            )
            self.assertFalse(r3["skipped_duplicate"])
            self.assertEqual(r3["channel_message_id"], 502)
            self.assertEqual(calls, ["sendDocument", "sendDocument"])

    def test_select_apk_asset_fail_closed_and_filter(self) -> None:
        ambiguous = [
            {"name": "KerneLab-a.apk"},
            {"name": "KerneLab-b.apk"},
        ]
        with self.assertRaisesRegex(RuntimeError, "Ambiguous"):
            pk.select_apk_asset(ambiguous, repo="tekocheng/kernelab-releases", tag="v1.0.0")
        picked = pk.select_apk_asset(ambiguous, repo="tekocheng/kernelab-releases", tag="v1.0.0", apk_filter="*-b.apk")
        self.assertEqual(picked["name"], "KerneLab-b.apk")


@unittest.skipUnless(NODE, "node is required to test bot/worker.js")
class TestWorkerKerneLabPromote(unittest.TestCase):
    def test_worker_klpromote_callback_and_promoteapp_command(self) -> None:
        wf_txt = (ROOT / ".github" / "workflows" / "promote-kernelab.yml").read_text(encoding="utf-8")
        declared_inputs = set(validate_mod.section_inputs(wf_txt, "workflow_dispatch", "promote-kernelab.yml"))
        self.assertTrue({"tag", "note", "dry_run"}.issubset(declared_inputs))

        worker_url = (ROOT / "bot" / "worker.js").resolve().as_uri()
        js = f"""
import worker, {{
  parsePromoteAppCommand,
  workflowTargetRepo,
}} from {json.dumps(worker_url)};

const env = {{
  TELEGRAM_BOT_TOKEN: "123456:TESTTOKEN",
  TELEGRAM_WEBHOOK_SECRET: "sec-123",
  ALLOWED_USER_IDS: "42",
  GH_TOKEN: "ghp_testtoken123456",
  GH_REPO: "tekocheng/kernel-builder",
  TELEGRAM_REPO: "tekocheng/telegram-artifact",
}};

// 1) Parser & repo routing
const pDefault = parsePromoteAppCommand("");
if (pDefault.workflow !== "promote-kernelab.yml" || pDefault.inputs.tag !== "latest" || pDefault.inputs.dry_run !== "false") {{
  throw new Error("Default /promoteapp mismatch: " + JSON.stringify(pDefault));
}}
const pDry = parsePromoteAppCommand("v1.0.1 dry Tested on marble");
if (pDry.inputs.tag !== "v1.0.1" || pDry.inputs.dry_run !== "true" || pDry.inputs.note !== "Tested on marble") {{
  throw new Error("Dry /promoteapp mismatch: " + JSON.stringify(pDry));
}}
const pBad = parsePromoteAppCommand("bad/tag");
if (!pBad.error) {{
  throw new Error("Expected invalid tag error");
}}
if (workflowTargetRepo(env, "promote-kernelab.yml") !== "tekocheng/telegram-artifact") {{
  throw new Error("promote-kernelab.yml must route to TELEGRAM_REPO");
}}

// 2) Mock fetch for Telegram & GitHub dispatch
const calls = [];
globalThis.fetch = async (url, init = {{}}) => {{
  const body = init.body ? JSON.parse(init.body) : null;
  calls.push({{ url: String(url), method: init.method || "GET", body }});
  if (String(url).includes("/dispatches")) {{
    return new Response(null, {{ status: 204 }});
  }}
  return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{
    status: 200,
    headers: {{ "Content-Type": "application/json" }},
  }});
}};

async function postUpdate(payload) {{
  const req = new Request("https://bot.example/", {{
    method: "POST",
    headers: {{
      "Content-Type": "application/json",
      "X-Telegram-Bot-Api-Secret-Token": "sec-123",
    }},
    body: JSON.stringify(payload),
  }});
  const res = await worker.fetch(req, env);
  if (res.status !== 200) throw new Error("Unexpected HTTP " + res.status);
}}

const baseMsg = {{
  message_id: 500,
  chat: {{ id: 42 }},
  reply_markup: {{
    inline_keyboard: [
      [{{ text: "Promote to Public", callback_data: "klpromote:ask:v1.0.1" }}],
      [{{ text: "Release", url: "https://github.com/tekocheng/kernelab-releases/releases/tag/v1.0.1" }}],
    ],
  }},
}};

// Step A: ask -> shows Confirm Promote + Cancel while keeping Release row
await postUpdate({{
  callback_query: {{ id: "cb1", from: {{ id: 42 }}, data: "klpromote:ask:v1.0.1", message: baseMsg }},
}});
const askEdit = calls.find((c) => c.url.includes("editMessageReplyMarkup"));
if (!askEdit || askEdit.body.reply_markup.inline_keyboard.length !== 2) {{
  throw new Error("ask should preserve existing rows: " + JSON.stringify(askEdit));
}}
if (askEdit.body.reply_markup.inline_keyboard[0][0].callback_data !== "klpromote:go:v1.0.1") {{
  throw new Error("Missing klpromote:go button");
}}

// Step B: go -> dispatches promote-kernelab.yml on tekocheng/telegram-artifact and removes klpromote row
calls.length = 0;
await postUpdate({{
  callback_query: {{ id: "cb2", from: {{ id: 42 }}, data: "klpromote:go:v1.0.1", message: baseMsg }},
}});
const disp = calls.find((c) => c.url.includes("/dispatches"));
if (!disp || !disp.url.includes("/repos/tekocheng/telegram-artifact/actions/workflows/promote-kernelab.yml/dispatches")) {{
  throw new Error("Wrong dispatch target: " + JSON.stringify(disp));
}}
if (disp.body.inputs.tag !== "v1.0.1" || disp.body.inputs.dry_run !== "false") {{
  throw new Error("Wrong dispatch inputs: " + JSON.stringify(disp.body));
}}
const afterEdit = calls.find((c) => c.url.includes("editMessageReplyMarkup"));
if (!afterEdit || afterEdit.body.reply_markup.inline_keyboard.length !== 1) {{
  throw new Error("Should remove klpromote row after dispatch");
}}

// Step C: /promoteapp v1.0.1 dry slash command
calls.length = 0;
await postUpdate({{
  message: {{ message_id: 501, from: {{ id: 42 }}, chat: {{ id: 42 }}, text: "/promoteapp v1.0.1 dry" }},
}});
const cmdDisp = calls.find((c) => c.url.includes("/dispatches"));
if (!cmdDisp || cmdDisp.body.inputs.tag !== "v1.0.1" || cmdDisp.body.inputs.dry_run !== "true") {{
  throw new Error("Slash command dispatch failed: " + JSON.stringify(cmdDisp));
}}

console.log("WORKER_KLPROMOTE_OK");
"""
        assert NODE is not None
        proc = subprocess.run(
            [NODE, "--input-type=module", "-e", js],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        self.assertIn("WORKER_KLPROMOTE_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
