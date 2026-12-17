"""Migrated bot & news regression guards preserved from kernel-builder audit suites."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import validate as validate_mod  # noqa: E402
from news import runner as news_runner  # noqa: E402
from news.state import FileStateStore  # noqa: E402

NODE = shutil.which("node")


def _resolve_builder_root() -> Path | None:
    env_dir = os.environ.get("BUILDER_ROOT", "").strip()
    if env_dir.lower() in {"none", "off", "0"}:
        return None
    if env_dir:
        cand = Path(env_dir).resolve()
        expected = cand / ".github" / "workflows" / "channel-manager.yml"
        if not expected.is_file():
            raise RuntimeError(f"BUILDER_ROOT={env_dir!r} is invalid: missing {expected}")
        return cand
    sibling = ROOT.parent / "kernel-builder"
    if (sibling / ".github" / "workflows" / "channel-manager.yml").is_file():
        return sibling
    return None


BUILDER_ROOT = _resolve_builder_root()


class BotAndNewsRegressionGuards(unittest.TestCase):
    @unittest.skipUnless(NODE, "node is required to test bot/worker.js")
    def test_worker_js_fixes_via_node(self) -> None:
        worker_url = (ROOT / "bot/worker.js").as_uri()
        node_code = f"""
import assert from 'node:assert/strict';
import worker, {{ summarizeRunLogs, renderCompatMessage, renderMenu }} from '{worker_url}';

const bigJobs = Array.from({{ length: 4 }}, (_, i) => ({{
  id: 100 + i,
  name: `build-job-${{i}} <very-long-name>`,
  conclusion: 'failure',
  steps: [{{ number: 1, name: 'Compile <kernel>', conclusion: 'failure' }}],
}}));
const anns = {{}};
for (const j of bigJobs) {{
  anns[String(j.id)] = [
    {{ annotation_level: 'failure', message: 'error: ' + 'x<y>&z '.repeat(50) }},
    {{ annotation_level: 'failure', message: 'error: ' + 'a<b>&c '.repeat(50) }},
    {{ annotation_level: 'failure', message: 'error: ' + 'm<n>&p '.repeat(50) }},
  ];
}}
const logMsg = summarizeRunLogs(
  {{ id: 99, name: 'Build Kernel', run_number: 5, conclusion: 'failure', html_url: 'https://github.com/o/r/actions/runs/99' }},
  bigJobs,
  anns,
  'o/r',
);
assert.ok(logMsg.text.length <= 3900);
assert.equal((logMsg.text.match(/<b>/g) || []).length, (logMsg.text.match(/<\\/b>/g) || []).length);
assert.equal((logMsg.text.match(/<code>/g) || []).length, (logMsg.text.match(/<\\/code>/g) || []).length);

const menuZ = renderMenu({{ kind: 'z', v: 0, s: 1, h: 1, tw: 0, dr: 0, k: 0 }});
assert.ok(menuZ.text.includes('Build Kernel Bouquet / Melt'));

const origFetch = globalThis.fetch;
try {{
  globalThis.fetch = async (url, init = {{}}) => {{
    if (String(url).includes('/releases?per_page=30')) {{
      const auth = init.headers && (init.headers.Authorization || init.headers.authorization);
      if (auth) {{
        return new Response(JSON.stringify({{ message: 'Resource not accessible by personal access token' }}), {{ status: 403 }});
      }}
      return new Response(JSON.stringify([
        {{ tag_name: 'lkm-calcite-r1', name: 'AOSPA LKM calcite', draft: false, body: 'aospa-lkm kernelsu.ko calcite deadbeef1234' }},
      ]), {{ status: 200, headers: {{ 'content-type': 'application/json' }} }});
    }}
    return new Response('not found', {{ status: 404 }});
  }};
  const compat = await renderCompatMessage({{ GH_TOKEN: 'ghp_actions_only', GH_REPO: 'tekocheng/kernel-builder' }}, '5.10.209-calcite-deadbeef12');
  assert.ok(compat.text.includes('lkm-calcite-r1'));

  const tgCalls = [];
  const ghDispatches = [];
  globalThis.fetch = async (url, init = {{}}) => {{
    const u = String(url);
    if (u.startsWith('https://api.telegram.org/')) {{
      const method = u.split('/').pop();
      tgCalls.push({{ method, body: JSON.parse(init.body || '{{}}') }});
      return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
    }}
    if (u.includes('/dispatches')) {{
      ghDispatches.push({{ url: u, body: JSON.parse(init.body || '{{}}') }});
      return new Response(null, {{ status: 204 }});
    }}
    return new Response(JSON.stringify({{}}), {{ status: 200 }});
  }};

  const env = {{
    TELEGRAM_BOT_TOKEN: '123:tok',
    TELEGRAM_WEBHOOK_SECRET: 'sec',
    ALLOWED_USER_IDS: '100',
    GH_TOKEN: 'ghp_test',
    GH_REPO: 'tekocheng/kernel-builder',
  }};

  await worker.fetch(new Request('https://bot.test/webhook', {{
    method: 'POST',
    headers: {{ 'x-telegram-bot-api-secret-token': 'sec', 'content-type': 'application/json' }},
    body: JSON.stringify({{
      callback_query: {{
        id: 'cb1',
        from: {{ id: 100 }},
        data: 'compat:lkm:evilbranch:not-a-sha',
        message: {{ chat: {{ id: -1001 }}, message_id: 10, message_thread_id: 55 }},
      }},
    }}),
  }}), env);
  assert.equal(ghDispatches.length, 0);
  assert.ok(tgCalls.some((c) => c.method === 'answerCallbackQuery' && c.body.show_alert === true));

  tgCalls.length = 0;
  await worker.fetch(new Request('https://bot.test/webhook', {{
    method: 'POST',
    headers: {{ 'x-telegram-bot-api-secret-token': 'sec', 'content-type': 'application/json' }},
    body: JSON.stringify({{
      callback_query: {{
        id: 'cb2',
        from: {{ id: 100 }},
        data: 'promote:go:aospa-r5',
        message: {{ chat: {{ id: -1001 }}, message_id: 11, message_thread_id: 55, reply_markup: {{ inline_keyboard: [] }} }},
      }},
    }}),
  }}), env);
  assert.equal(ghDispatches.length, 1);
  const sent = tgCalls.find((c) => c.method === 'sendMessage');
  assert.ok(sent, 'Expected promote confirmation sendMessage');
  assert.equal(sent.body.message_thread_id, 55);
}} finally {{
  globalThis.fetch = origFetch;
}}
console.log('NODE_OK');
"""
        res = subprocess.run([NODE, "--input-type=module", "-e", node_code], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("NODE_OK", res.stdout)

    @unittest.skipUnless(NODE, "node is required to test bot/worker.js")
    def test_bot_extract_release_sha256_and_compat_uname_with_g_prefix(self) -> None:
        script = r"""
import { summarizeLatestReleases, parseCompatUname } from './bot/worker.js';

const shaNm = 'a'.repeat(64);
const shaKsu = 'b'.repeat(64);
const body = [
  '## AOSPA Marble LKM (calcite | KernelSU-Official v3.3.2)',
  '',
  '- **Vermagic:** `5.10.272-calcite-4512be1ce8-m228ad48b-d3c821dc3 SMP preempt mod_unload modversions aarch64`',
  '',
  '### SHA-256 Checksums',
  '```text',
  `${shaNm}  NoMount-marble-calcite-v2.3.1.zip`,
  `${shaKsu}  kernelsu-lkm-KernelSU-Official-calcite-v3.3.2.zip`,
  '```',
  '<!-- release-audit:{"source":"aospa-lkm"} -->',
].join('\n');

const rel = {
  tag_name: 'lkm-calcite-r10',
  name: 'AOSPA Marble LKM (calcite | KernelSU-Official v3.3.2)',
  published_at: '2026-12-13T10:00:00Z',
  html_url: 'https://github.com/tekocheng/kernel-builder/releases/tag/lkm-calcite-r10',
  body,
  assets: [
    { name: 'NoMount-marble-calcite-v2.3.1.zip', size: 150000, download_count: 1 },
    { name: 'kernelsu-lkm-KernelSU-Official-calcite-v3.3.2.zip', size: 155000, download_count: 2 },
  ],
};

const summary = summarizeLatestReleases([rel], 'tekocheng/kernel-builder', 'lkm');
const parsed = parseCompatUname('5.10.226-calcite-g1a2b3c4d5e6f');
console.log(JSON.stringify({ text: summary.text, parsed }));
"""
        proc = subprocess.run([NODE, "--input-type=module", "-e", script], cwd=str(ROOT), capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIn("aaaaaaaaaaaa", data["text"])
        self.assertNotIn("bbbbbbbbbbbb", data["text"])
        self.assertEqual(data["parsed"]["aospaBranch"], "calcite")
        self.assertEqual(data["parsed"]["aospaSha"], "1a2b3c4d5e6f")

    @unittest.skipUnless(NODE, "node is required to test bot/worker.js")
    def test_bot_aospa_lkm_filter_announce_silent_word_and_manager_aliases(self) -> None:
        proc = subprocess.run(
            [
                NODE,
                "--input-type=module",
                "-e",
                r"""
                import { summarizeRomReleases, summarizeLatestReleases } from './bot/src/releases_diff.js';
                import { summarizeRollbackCandidates, summarizeBuildStats } from './bot/src/ops_health.js';
                import { sanitizeAnnounceBody } from './bot/src/channel_news.js';
                import { parseQuickCommand, parseDryRunCommand } from './bot/worker.js';

                const lkmRel = {
                  id: 99,
                  tag_name: 'lkm-calcite-r5',
                  name: 'AOSPA Marble LKM (calcite)',
                  published_at: '2026-12-15T00:00:00Z',
                  draft: false,
                  body: '<!-- release-audit:{"device":"marble","source":"aospa-lkm","entries":[]} -->',
                  assets: [{ name: 'kernelsu-lkm-KernelSU-Official-calcite-v3.3.2.zip', size: 120000, download_count: 5 }],
                };
                const r1 = summarizeRomReleases([lkmRel], 'o/r', 'AOSPA LKM');
                if (!r1.text.includes('lkm-calcite-r5')) throw new Error('summarizeRomReleases failed: ' + r1.text);
                const r2 = summarizeRollbackCandidates([lkmRel], 'o/r', 'AOSPA LKM');
                if (!r2.text.includes('lkm-calcite-r5')) throw new Error('summarizeRollbackCandidates failed: ' + r2.text);
                const r3 = summarizeLatestReleases([lkmRel], 'o/r', 'AOSPA LKM');
                const refreshBtn = r3.reply_markup.inline_keyboard.flat().find(b => b.callback_data && b.callback_data.startsWith('latest:r:'));
                if (!refreshBtn || refreshBtn.callback_data !== 'latest:r:aospa-lkm') {
                  throw new Error('Bad latest refresh callback: ' + JSON.stringify(refreshBtn));
                }
                const st = summarizeBuildStats([], [lkmRel], 'o/r', 'AOSPA LKM');
                const stBtn = st.reply_markup.inline_keyboard.flat().find(b => b.text === 'Refresh' && b.callback_data && b.callback_data.startsWith('stats:f:'));
                if (!stBtn || stBtn.callback_data !== 'stats:f:aospa-lkm') {
                  throw new Error('Bad stats refresh callback: ' + JSON.stringify(stBtn));
                }

                const san = sanitizeAnnounceBody('silent maintenance tonight');
                if (san.text !== 'silent maintenance tonight') throw new Error('Swallowed leading silent: ' + JSON.stringify(san));

                const q = parseQuickCommand('aospa', 'ksunext');
                if (q.error || !q.inputs || q.inputs.build_kernelsu_next !== 'true') throw new Error('parseQuickCommand rejected ksunext');
                const d = parseDryRunCommand('aospa suki');
                if (d.error || !d.inputs || d.inputs.manager !== 'sukisu-nova') throw new Error('parseDryRunCommand rejected suki');
                console.log('OK');
                """,
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("OK", proc.stdout)

    def test_news_runner_global_cap_defers_unseen_and_cold_start_error_still_seeds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = tmp / "feeds.json"
            cfg.write_text(
                json.dumps(
                    {
                        "defaults": {"global_max_posts_per_run": 1, "max_posts_per_run": 2, "auto_directory": False},
                        "feeds": [
                            {"id": "f1", "name": "Feed 1", "type": "github_release", "repo": "o/f1", "enabled": True},
                            {"id": "f2", "name": "Feed 2", "type": "github_release", "repo": "o/f2", "enabled": True},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            store = FileStateStore(tmp / "state.json")
            store.save(
                {
                    "version": 1,
                    "feeds": {
                        "f1": {"seen_ids": ["v1"], "last_id": "v1", "seeded": True},
                        "f2": {"seen_ids": ["v1"], "last_id": "v1", "seeded": True},
                    },
                }
            )

            def fake_api(url: str, **_kw: object) -> str:
                if "o/f1" in url:
                    return json.dumps([{"tag_name": "v2", "name": "v2", "published_at": "2026-12-16T00:00:00Z", "html_url": "https://github.com/o/f1/releases/tag/v2"}])
                return json.dumps([{"tag_name": "v2", "name": "v2", "published_at": "2026-12-16T00:00:00Z", "html_url": "https://github.com/o/f2/releases/tag/v2"}])

            posted: list[str] = []

            def fake_tg(url: str, payload: dict) -> dict:
                if str(url).endswith("/sendMessage"):
                    posted.append(str(payload.get("text", "")))
                return {"ok": True, "result": {"message_id": len(posted) + 1}}

            res1 = news_runner.run_news_feed(
                config_path=cfg,
                state_store=store,
                bot_token="tok",
                targets=[("-1001", "")],
                api_getter=fake_api,
                tg_poster=fake_tg,
                global_max_posts=1,
                post_delay=0,
            )
            self.assertEqual(res1["posted"], 1)
            self.assertEqual(len(posted), 1)
            st1 = store.load()
            self.assertIn("rel:v2", st1["feeds"]["f1"]["seen_ids"])
            self.assertNotIn("rel:v2", st1["feeds"]["f2"]["seen_ids"])

            res2 = news_runner.run_news_feed(
                config_path=cfg,
                state_store=store,
                bot_token="tok",
                targets=[("-1001", "")],
                api_getter=fake_api,
                tg_poster=fake_tg,
                post_delay=0,
            )
            self.assertEqual(res2["posted"], 1)
            self.assertEqual(len(posted), 2)
            self.assertIn("rel:v2", store.load()["feeds"]["f2"]["seen_ids"])

            store2 = FileStateStore(tmp / "state2.json")
            fail_once = {"fail": True}

            def flaky_api(url: str, **_kw: object) -> str:
                if fail_once["fail"]:
                    raise RuntimeError("transient 502")
                return json.dumps([
                    {"tag_name": "v10", "name": "v10", "published_at": "2026-12-16T00:00:00Z", "html_url": "https://github.com/o/f1/releases/tag/v10"},
                    {"tag_name": "v9", "name": "v9", "published_at": "2026-12-15T00:00:00Z", "html_url": "https://github.com/o/f1/releases/tag/v9"},
                ])

            posted.clear()
            news_runner.run_news_feed(
                config_path=cfg,
                state_store=store2,
                feed_filter="f1",
                bot_token="tok",
                targets=[("-1001", "")],
                api_getter=flaky_api,
                tg_poster=fake_tg,
                post_delay=0,
            )
            self.assertFalse(store2.load()["feeds"]["f1"].get("seeded", True))
            fail_once["fail"] = False
            rec = news_runner.run_news_feed(
                config_path=cfg,
                state_store=store2,
                feed_filter="f1",
                bot_token="tok",
                targets=[("-1001", "")],
                api_getter=flaky_api,
                tg_poster=fake_tg,
                post_delay=0,
            )
            self.assertEqual(rec["posted"], 0)
            self.assertEqual(rec["seeded"], 1)
            self.assertEqual(posted, [])

    @unittest.skipUnless(NODE, "node is required to test bot/worker.js")
    def test_bot_diff_kmi_and_preflight_wiring(self) -> None:
        js_code = """
import { formatReleaseDiff, parsePreflightCommand, getOpsAction } from './bot/worker.js';
const oldAudit = {
  v: 1, device: 'marble', source: 'evolutionx', kernel_commit: 'aaaa11112222',
  entries: [{
    key: 'evolutionx/kernelsu-next', zip_name: 'Evo.zip',
    image_size_bytes: 20 * 1024 * 1024, zip_size_bytes: 25 * 1024 * 1024,
    modules_count: 10, lto: 'thin', cfi: 'y', tracked: { KSU: 'y' },
    kmi: { status: 'ok', base_symbols: 4000, changed_count: 0, removed_count: 0, digest: '1111222233334444' }
  }]
};
const newAudit = {
  v: 1, device: 'marble', source: 'evolutionx', kernel_commit: 'bbbb33334444',
  entries: [{
    key: 'evolutionx/kernelsu-next', zip_name: 'Evo.zip',
    image_size_bytes: 21 * 1024 * 1024, zip_size_bytes: 28 * 1024 * 1024,
    modules_count: 10, lto: 'thin', cfi: 'y', tracked: { KSU: 'y' },
    kmi: { status: 'mismatch', base_symbols: 4000, changed_count: 2, removed_count: 1, digest: '1111222233334444' }
  }]
};
const older = { tag_name: 'evo-r1', published_at: '2026-01-01T00:00:00Z', body: `<!-- release-audit:${JSON.stringify(oldAudit)} -->`, assets: [] };
const newer = { tag_name: 'evo-r2', published_at: '2026-01-02T00:00:00Z', body: `<!-- release-audit:${JSON.stringify(newAudit)} -->`, assets: [] };
const out = formatReleaseDiff(older, newer, 'tekocheng/kernel-builder', 'evolutionx');
if (!out.text.includes('ZIP 25.0 MiB -&gt; 28.0 MiB (+3.00 MiB)')) throw new Error('missing ZIP delta: ' + out.text);
if (!out.text.includes('KMI OK -&gt; MISMATCH (2 CRC / 1 rm)')) throw new Error('missing KMI transition: ' + out.text);
if (!out.text.includes('KMI ABI regressed')) throw new Error('missing KMI alert: ' + out.text);

const a = parsePreflightCommand('evox stable kconfig=ntsync,bbr ref=main notg');
if (a.workflow !== 'preflight.yml' || a.inputs.kernel_source !== 'evolutionx' || a.inputs.susfs !== 'stable' || a.inputs.extra_kconfig !== 'ntsync,bbr' || a.inputs.source_ref !== 'main' || a.inputs.notify_telegram !== 'false') {
  throw new Error('bad preflight parse: ' + JSON.stringify(a));
}
if (!parsePreflightCommand('source=doesnotexist').error) throw new Error('expected error for bad source');
const op = getOpsAction('preflight');
if (!op || op.workflow !== 'preflight.yml') throw new Error('missing preflight ops action');
console.log('BOT_GUARD_OK');
"""
        res = subprocess.run([NODE, "--input-type=module", "-e", js_code], cwd=str(ROOT), capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("BOT_GUARD_OK", res.stdout)

    @unittest.skipUnless(NODE, "node is required to test bot/worker.js")
    def test_bot_channel_commands_html_fallback_and_pagination(self) -> None:
        declared = None
        if BUILDER_ROOT is not None:
            wf_txt = (BUILDER_ROOT / ".github" / "workflows" / "channel-manager.yml").read_text(encoding="utf-8")
            declared = set(validate_mod.section_inputs(wf_txt, "workflow_dispatch", "channel-manager.yml"))

        script = """
        import worker, * as w from './bot/worker.js';

        const parsed = {
          editNote: w.parseEditCaptionCommand('marble-aospa-r40 Hotfix WiFi driver'),
          editProseWords: w.parseEditCaptionCommand('marble-aospa-r40 Clear Dalvik cache and fix audio sync'),
          editSync: w.parseEditCaptionCommand('marble-aospa-r40 --sync'),
          editSyncBareDry: w.parseEditCaptionCommand('marble-aospa-r40 --sync dry'),
          editBareDryOnly: w.parseEditCaptionCommand('marble-aospa-r40 dry'),
          editClear: w.parseEditCaptionCommand('marble-aospa-r40 --clear --dry'),
          editGithubAllowed: w.parseEditCaptionCommand('marble-aospa-r40 see https://github.com/a/b'),
          editProtected: w.parseEditCaptionCommand('telegram-channel-state hello'),
          pinRefresh: w.parsePinIndexCommand(''),
          pinRepin: w.parsePinIndexCommand('repin dry'),
        };

        const emptyView = w.summarizeChannelState({ v: 1, updated_at: '', targets: {}, posts_by_tag: {} }, 'tekocheng/kernel-builder');

        const state = {
          v: 1,
          updated_at: '2026-12-14T12:00:00Z',
          targets: {
            '-100555': {
              chat_id: '-100555',
              chat_username: 'paged_chan',
              index_message_id: 99,
              slots: {
                'marble:aospa-shadedark:kernelsu': {
                  tag: 'marble-aospa-r101',
                  title: 'marble-AOSPA-KSU',
                  message_id: 300,
                  link: 'https://t.me/paged_chan/300',
                  promoted_at: '2026-12-14T11:00:00Z',
                },
              },
            },
          },
          posts_by_tag: {},
        };
        const stateRel = {
          tag_name: 'telegram-channel-state',
          draft: true,
          body: '<!-- telegram-channel-state:' + JSON.stringify(state) + ' -->',
        };
        const page1 = Array.from({ length: 100 }, (_, i) => ({ tag_name: `rel-${i}`, draft: false, body: '' }));

        const calls = [];
        globalThis.fetch = async (url, init) => {
          const u = String(url);
          const body = init && init.body ? JSON.parse(init.body) : null;
          calls.push({ url: u, body });
          if (u.includes('/releases?per_page=100&page=2')) {
            return new Response(JSON.stringify([stateRel]), { status: 200 });
          }
          if (u.includes('/releases?per_page=100')) {
            return new Response(JSON.stringify(page1), { status: 200 });
          }
          if (u.includes('/dispatches')) {
            return new Response(null, { status: 204 });
          }
          if (u.includes('/sendMessage') && body && body.parse_mode === 'HTML') {
            return new Response(JSON.stringify({ ok: false, error_code: 400, description: 'Bad Request: can\\'t parse entities' }), { status: 400 });
          }
          return new Response(JSON.stringify({ ok: true, result: { message_id: 1 } }), { status: 200 });
        };

        const env = {
          TELEGRAM_BOT_TOKEN: '123:TOK',
          TELEGRAM_WEBHOOK_SECRET: 'sec_chan',
          ALLOWED_USER_IDS: '777',
          GH_TOKEN: 'ghp_test',
          GH_REPO: 'tekocheng/kernel-builder',
        };

        async function sendUpdate(payload) {
          return worker.fetch(new Request('https://w.example/', {
            method: 'POST',
            headers: { 'X-Telegram-Bot-Api-Secret-Token': 'sec_chan', 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          }), env);
        }

        await sendUpdate({ message: { chat: { id: 777 }, from: { id: 777 }, text: '/channel' } });
        await sendUpdate({ message: { chat: { id: 777 }, from: { id: 777 }, text: '/editcaption marble-aospa-r101 Verified on Calcite' } });
        await sendUpdate({ message: { chat: { id: 777 }, from: { id: 777 }, text: '/pinindex repin' } });
        await sendUpdate({
          callback_query: {
            id: 'cb1',
            from: { id: 777 },
            data: 'chan:rmgo:marble-aospa-r101',
            message: { chat: { id: 777 }, message_id: 55 },
          },
        });

        console.log(JSON.stringify({ parsed, emptyView, calls }));
        """
        proc = subprocess.run([NODE, "--input-type=module", "-e", script], cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)

        for key in ("editNote", "editSync", "editClear", "pinRefresh", "pinRepin"):
            p = out["parsed"][key]
            self.assertNotIn("error", p, p)
            self.assertEqual(p["workflow"], "channel-manager.yml")
            if declared is not None:
                self.assertEqual(set(p["inputs"].keys()) - declared, set())

        self.assertIn("&lt;tag&gt;", out["emptyView"]["text"])
        self.assertNotIn("<tag>", out["emptyView"]["text"])
        self.assertIn("error", out["parsed"]["editProtected"])

        gh_urls = [c["url"] for c in out["calls"] if "/releases?per_page=100" in c["url"]]
        self.assertEqual(len(gh_urls), 2)
        self.assertTrue(gh_urls[1].endswith("&page=2"))

        dispatches = [c for c in out["calls"] if "/workflows/channel-manager.yml/dispatches" in c["url"]]
        self.assertEqual(len(dispatches), 3)
        self.assertEqual(dispatches[0]["body"]["inputs"]["action"], "edit-caption")
        self.assertEqual(dispatches[1]["body"]["inputs"]["action"], "repin-index")
        self.assertEqual(dispatches[2]["body"]["inputs"]["action"], "remove-slot")

        # Verify plain-text retry happened after HTML 400
        sends = [c for c in out["calls"] if "/sendMessage" in c["url"]]
        self.assertTrue(any(c["body"].get("parse_mode") == "HTML" for c in sends))
        self.assertTrue(any("parse_mode" not in c["body"] for c in sends))

    @unittest.skipUnless(NODE, "node is required to test bot/worker.js")
    def test_worker_device_options_and_restore_zip_filtering(self) -> None:
        js = """
        import * as w from './bot/worker.js';
        const badDev = w.parsePreflightCommand('evolutionx device=unknown_phone');
        const goodDev = w.parsePreflightCommand('evolutionx device=marble');
        const rb = w.summarizeRollbackCandidates(
          [
            { tag_name: 'restore-only-r1', name: 'Restore only', published_at: '2026-04-12T10:00:00Z', assets: [{ name: 'restore-boot-marble.zip', size: 1000 }] },
            { tag_name: 'evo-r2', name: 'Evolution X r2', published_at: '2026-04-12T10:00:00Z', assets: [{ name: 'restore-boot-marble.zip', size: 1000 }, { name: 'EvoX-marble-KSUN.zip', size: 22000000 }] },
          ],
          'tekocheng/kernel-builder',
          ''
        );
        const diff = w.formatReleaseDiff(
          { tag_name: 'evo-r1', body: '<!-- release-audit: {"source":"evolutionx","entries":[{"key":"evolutionx/ksun","image_size_bytes":20971520}]} -->', assets: [{ name: 'restore-boot-marble.zip', size: 1048576 }, { name: 'EvoX-r1.zip', size: 20971520 }] },
          { tag_name: 'evo-r2', body: '<!-- release-audit: {"source":"evolutionx","entries":[{"key":"evolutionx/ksun","image_size_bytes":20971520}]} -->', assets: [{ name: 'restore-boot-marble.zip', size: 1048576 }, { name: 'EvoX-r2.zip', size: 22020096 }] },
          'tekocheng/kernel-builder'
        );
        console.log(JSON.stringify({
          badDev,
          goodDev,
          rbText: rb.text,
          diffText: diff.text,
          aospOk: w.parseQuickCommand('aosp', 'evolutionx next device=marble'),
          aospBad: w.parseQuickCommand('aosp', 'evolutionx device=unknown_phone'),
          aospaOk: w.parseQuickCommand('aospa', 'next dev=marble'),
          pzqqtBlocked: w.parseQuickCommand('melt', 'device=marble'),
          dryOk: w.parseDryRunCommand('evolutionx device=marble'),
          dryBad: w.parseDryRunCommand('evolutionx dev=unknown_phone'),
        }));
        """
        proc = subprocess.run([NODE, "--input-type=module", "-e", js], cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout)
        self.assertIn("Unknown device", res["badDev"]["error"])
        self.assertEqual(res["goodDev"]["inputs"]["device"], "marble")
        self.assertNotIn("restore-only-r1", res["rbText"])
        self.assertIn("evo-r2", res["rbText"])
        self.assertIn("1 ZIP", res["rbText"])
        self.assertIn("20.0 MiB -&gt; 21.0 MiB", res["diffText"])
        self.assertEqual(res["aospOk"]["inputs"]["device"], "marble")
        self.assertIn("Unknown device", res["aospBad"]["error"])
        self.assertEqual(res["aospaOk"]["inputs"]["device"], "marble")
        self.assertIn("marble", res["pzqqtBlocked"]["error"])
        self.assertEqual(res["dryOk"]["inputs"]["device"], "marble")
        self.assertIn("Unknown device", res["dryBad"]["error"])


if __name__ == "__main__":
    unittest.main()
