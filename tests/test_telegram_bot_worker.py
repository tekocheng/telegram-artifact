import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

import scripts.validate as validate_mod

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "bot" / "worker.js"
NODE = shutil.which("node")


def _resolve_builder_root() -> Path | None:
    env_dir = os.environ.get("BUILDER_ROOT", "").strip()
    if env_dir.lower() in {"none", "off", "0"}:
        return None
    if env_dir:
        cand = Path(env_dir).resolve()
        expected = cand / ".github" / "workflows" / "build-aosp.yml"
        if not expected.is_file():
            raise RuntimeError(f"BUILDER_ROOT={env_dir!r} is invalid: missing {expected}")
        return cand
    sibling = ROOT.parent / "kernel-builder"
    if (sibling / ".github" / "workflows" / "build-aosp.yml").is_file():
        return sibling
    return None


BUILDER_ROOT = _resolve_builder_root()


@unittest.skipUnless(NODE, "node is required to test bot/worker.js")
class TelegramBotWorkerTests(unittest.TestCase):
    def run_node(self, script: str) -> dict:
        proc = subprocess.run(
            [NODE, "--input-type=module", "-e", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            self.fail(f"node failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return json.loads(proc.stdout)

    def test_worker_syntax_is_valid(self) -> None:
        files = [WORKER, *sorted((ROOT / "bot" / "src").glob("*.js"))]
        for path in files:
            proc = subprocess.run([NODE, "--check", str(path)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"{path.name}: {proc.stderr}")

    def test_aosp_sources_and_workflow_inputs_match_actual_workflows(self) -> None:
        expected_aosp_sources = None
        declared_inputs = None
        if BUILDER_ROOT is not None:
            aosp_wf = (BUILDER_ROOT / ".github" / "workflows" / "build-aosp.yml").read_text(encoding="utf-8")
            aospa_wf = (BUILDER_ROOT / ".github" / "workflows" / "build-aospa.yml").read_text(encoding="utf-8")
            pzqqt_wf = (BUILDER_ROOT / ".github" / "workflows" / "build-pzqqt.yml").read_text(encoding="utf-8")

            expected_aosp_sources = validate_mod.workflow_choice_options(aosp_wf, "kernel_source")
            declared_inputs = {
                "build-aosp.yml": set(validate_mod.section_inputs(aosp_wf, "workflow_dispatch", "build-aosp.yml")),
                "build-aospa.yml": set(validate_mod.section_inputs(aospa_wf, "workflow_dispatch", "build-aospa.yml")),
                "build-pzqqt.yml": set(validate_mod.section_inputs(pzqqt_wf, "workflow_dispatch", "build-pzqqt.yml")),
            }

        out = self.run_node(
            """
            import * as w from './bot/worker.js';
            const payloads = [
              w.parseQuickCommand('aospa', 'ksu ksu-next susfs=stable nomount=stable droidspaces lto=full scope=image-only kconfig=ntsync,mglru nohash draft ref=uvite name=test tc=android-r596125'),
              w.parseQuickCommand('aosp', 'evolutionx sukisu bakasu susfs=latest nomount=dev droidspaces lto=thin scope=full kconfig=bbr ref=lineage-22 name=myk tc=auto'),
              w.parseQuickCommand('melt', 'susfs=stable kconfig=ntsync,mglru nohash draft ref=melt-rebase name=MyMelt tc=llvm-slim-23.1.8'),
              w.parseQuickCommand('bouquet', 'susfs=none draft'),
            ];
            const menus = [
              w.renderRootMenu(),
              w.renderMenu({ kind: 'p', m: 15, s: 's', nm: 'd', d: 1, l: 'f', sc: 'm', h: 0, dr: 1, k: 15 }),
              w.renderMenu({ kind: 'a', src: w.AOSP_SOURCES.length - 1, m: 15, s: 's', nm: 'd', d: 1, l: 'f', sc: 'm', h: 0, dr: 1, k: 15 }),
              w.renderMenu({ kind: 'z', v: 'm', s: 's', h: 0, dr: 1, k: 15 }),
            ];
            const callbacks = [];
            for (const menu of menus) {
              for (const row of menu.reply_markup.inline_keyboard) {
                for (const btn of row) {
                  if (btn.callback_data) callbacks.push(btn.callback_data);
                }
              }
            }
            console.log(JSON.stringify({ sources: w.AOSP_SOURCES, payloads, callbacks }));
            """
        )

        if expected_aosp_sources is not None:
            self.assertEqual(sorted(out["sources"]), sorted(expected_aosp_sources))

        for payload in out["payloads"]:
            self.assertNotIn("error", payload, payload)
            wf = payload["workflow"]
            if declared_inputs is not None:
                self.assertIn(wf, declared_inputs)
                unknown = sorted(set(payload["inputs"].keys()) - declared_inputs[wf])
                self.assertEqual(unknown, [], f"{wf} received undeclared inputs: {unknown}")
            for val in payload["inputs"].values():
                self.assertIsInstance(val, str, f"GitHub dispatch inputs must be strings: {payload}")

        for cb in out["callbacks"]:
            self.assertLessEqual(
                len(cb.encode("utf-8")),
                64,
                f"Telegram callback_data exceeds 64 bytes: {cb!r}",
            )

    def test_auth_fail_closed_and_end_to_end_dispatch(self) -> None:
        out = self.run_node(
            """
            import worker, { isAllowedUser, decodeState, applyStateAction, encodeState } from './bot/worker.js';

            const authChecks = {
              emptyEnv: isAllowedUser(123, {}),
              mismatch: isAllowedUser(999, { ALLOWED_USER_IDS: '123, 456' }),
              match: isAllowedUser(456, { ALLOWED_USER_IDS: '123, 456' }),
              nonNumeric: isAllowedUser('123;drop', { ALLOWED_USER_IDS: '123' }),
            };

            const calls = [];
            globalThis.fetch = async (url, init) => {
              calls.push({ url: String(url), method: (init && init.method) || 'GET', body: init && init.body ? JSON.parse(init.body) : null });
              if (String(url).includes('/dispatches')) {
                return new Response(null, { status: 204 });
              }
              return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200 });
            };

            const env = {
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec_abc',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
              GH_REPO: 'tekocheng/kernel-builder',
            };

            const getRes = await worker.fetch(new Request('https://w.example/', { method: 'GET' }), env);
            const badSecretRes = await worker.fetch(new Request('https://w.example/', {
              method: 'POST',
              headers: { 'X-Telegram-Bot-Api-Secret-Token': 'wrong' },
              body: JSON.stringify({}),
            }), env);
            const unsetSecretRes = await worker.fetch(new Request('https://w.example/', {
              method: 'POST',
              body: JSON.stringify({}),
            }), { ...env, TELEGRAM_WEBHOOK_SECRET: '   ' });

            // Unauthorized user should produce zero outbound API calls
            const unauthRes = await worker.fetch(new Request('https://w.example/', {
              method: 'POST',
              headers: { 'X-Telegram-Bot-Api-Secret-Token': 'sec_abc' },
              body: JSON.stringify({ message: { from: { id: 999 }, chat: { id: 999 }, text: '/aospa' } }),
            }), env);
            const callsAfterUnauth = calls.length;

            // Authorized user dispatches /aospa
            const okRes = await worker.fetch(new Request('https://w.example/', {
              method: 'POST',
              headers: { 'X-Telegram-Bot-Api-Secret-Token': 'sec_abc' },
              body: JSON.stringify({
                message: { from: { id: 777 }, chat: { id: 777 }, text: '/aospa ksu susfs=stable nomount=stable droidspaces lto=full kconfig=ntsync,mglru' }
              }),
            }), env);

            // Round-trip callback decode/toggle/encode
            const dec = decodeState('p:1:ln0ti10:0:d');
            const toggled = applyStateAction(dec.state, dec.action);
            const encodedGo = encodeState(toggled, 'go');

            console.log(JSON.stringify({
              authChecks,
              getStatus: getRes.status,
              badSecretStatus: badSecretRes.status,
              unsetSecretStatus: unsetSecretRes.status,
              unauthStatus: unauthRes.status,
              callsAfterUnauth,
              okStatus: okRes.status,
              calls,
              encodedGo,
            }));
            """
        )

        self.assertFalse(out["authChecks"]["emptyEnv"])
        self.assertFalse(out["authChecks"]["mismatch"])
        self.assertTrue(out["authChecks"]["match"])
        self.assertFalse(out["authChecks"]["nonNumeric"])
        self.assertEqual(out["getStatus"], 200)
        self.assertEqual(out["badSecretStatus"], 401)
        self.assertEqual(out["unsetSecretStatus"], 401)
        self.assertEqual(out["unauthStatus"], 200)
        self.assertEqual(out["callsAfterUnauth"], 0)
        self.assertEqual(out["okStatus"], 200)
        self.assertEqual(out["encodedGo"], "p:1:ln1ti10:0:go")

        dispatch_call = next(c for c in out["calls"] if "/dispatches" in c["url"])
        self.assertIn("/workflows/build-aospa.yml/dispatches", dispatch_call["url"])
        self.assertEqual(dispatch_call["body"]["ref"], "main")
        self.assertEqual(dispatch_call["body"]["inputs"]["build_kernelsu"], "true")
        self.assertEqual(dispatch_call["body"]["inputs"]["susfs"], "stable")
        self.assertEqual(dispatch_call["body"]["inputs"]["nomount"], "stable")
        self.assertEqual(dispatch_call["body"]["inputs"]["droidspaces"], "true")
        self.assertEqual(dispatch_call["body"]["inputs"]["lto"], "full")
        self.assertEqual(dispatch_call["body"]["inputs"]["extra_kconfig"], "ntsync, mglru")

    def test_audit_fixes_status_filter_error_feedback_last_mgr_kconfig_spaces_and_repo_norm(self) -> None:
        toolchains_cfg = (
            json.loads((BUILDER_ROOT / "config" / "toolchains.json").read_text(encoding="utf-8"))
            if BUILDER_ROOT is not None
            else None
        )
        out = self.run_node(
            """
            import worker, {
              parseQuickCommand,
              repoFromEnv,
              TOOLCHAINS_PZQQT,
              TOOLCHAINS_STANDARD,
            } from './bot/worker.js';

            const kconfigSpaced = parseQuickCommand('aospa', 'ksu kconfig=ntsync, mglru, bbr lto=full');
            const meltBadTc = parseQuickCommand('melt', 'tc=auto');
            const meltBadFlag = parseQuickCommand('melt', 'droidspaces');
            const repoNormUrl = repoFromEnv({ GH_REPO: 'https://github.com/tekocheng/kernel-builder.git/' });
            let badRepoErr = '';
            try { repoFromEnv({ GH_REPO: 'not a repo' }); } catch (e) { badRepoErr = e.message; }

            const calls = [];
            globalThis.fetch = async (url, init) => {
              calls.push({ url: String(url), body: init && init.body ? JSON.parse(init.body) : null });
              if (String(url).includes('/actions/runs?')) {
                return new Response(JSON.stringify({
                  workflow_runs: [
                    { id: 1, name: 'Validate Builder', run_number: 310, status: 'completed', conclusion: 'success' },
                    { id: 2, name: 'pages-build-deployment', run_number: 40, status: 'completed', conclusion: 'success' },
                    { id: 3, name: 'Build Kernel AOSPA', run_number: 28, status: 'in_progress', conclusion: null },
                    { id: 4, name: 'Build Kernel AOSP', run_number: 65, status: 'completed', conclusion: 'success' },
                  ],
                }), { status: 200 });
              }
              return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200 });
            };

            const env = {
              TELEGRAM_BOT_TOKEN: '123:TOK_SECRET',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_tok_secret',
            };

            // 1. /status filters out Validate Builder & pages-build-deployment
            await worker.fetch(new Request('https://w.example/', {
              method: 'POST',
              headers: { 'X-Telegram-Bot-Api-Secret-Token': 'sec' },
              body: JSON.stringify({ message: { from: { id: 777 }, chat: { id: 777 }, text: '/status' } }),
            }), env);
            const statusMsg = calls.find((c) => c.url.includes('/sendMessage')).body.text;

            // 2. Unchecking last manager sends toast and skips editMessageText
            calls.length = 0;
            await worker.fetch(new Request('https://w.example/', {
              method: 'POST',
              headers: { 'X-Telegram-Bot-Api-Secret-Token': 'sec' },
              body: JSON.stringify({
                callback_query: {
                  id: 'cb1',
                  from: { id: 777 },
                  message: { chat: { id: 777 }, message_id: 10 },
                  data: 'p:1:ln0ti10:0:m1',
                },
              }),
            }), env);
            const lastMgrCalls = calls.map((c) => c.url.split('/').pop());
            const lastMgrToast = calls[0].body.text;

            // 3. Missing GH_TOKEN inside callback sends alert instead of spinning forever
            calls.length = 0;
            await worker.fetch(new Request('https://w.example/', {
              method: 'POST',
              headers: { 'X-Telegram-Bot-Api-Secret-Token': 'sec' },
              body: JSON.stringify({
                callback_query: {
                  id: 'cb2',
                  from: { id: 777 },
                  message: { chat: { id: 777 }, message_id: 10 },
                  data: 'status:refresh',
                },
              }),
            }), { TELEGRAM_BOT_TOKEN: '123:TOK', TELEGRAM_WEBHOOK_SECRET: 'sec', ALLOWED_USER_IDS: '777' });
            const missingTokenAlert = calls[0].body;

            console.log(JSON.stringify({
              toolchainsPzqqt: TOOLCHAINS_PZQQT,
              toolchainsStd: TOOLCHAINS_STANDARD,
              kconfigSpaced,
              meltBadTc,
              meltBadFlag,
              repoNormUrl,
              badRepoErr,
              statusMsg,
              lastMgrCalls,
              lastMgrToast,
              missingTokenAlert,
            }));
            """
        )

        if toolchains_cfg is not None:
            self.assertEqual(sorted(out["toolchainsPzqqt"]), sorted(toolchains_cfg.keys()))
            self.assertEqual(sorted(out["toolchainsStd"]), sorted(["auto", *toolchains_cfg.keys()]))
        self.assertEqual(out["kconfigSpaced"]["inputs"]["extra_kconfig"], "ntsync, mglru, bbr")
        self.assertIn("error", out["meltBadTc"])
        self.assertIn("error", out["meltBadFlag"])
        self.assertEqual(out["repoNormUrl"], "tekocheng/kernel-builder")
        self.assertIn("owner/repo", out["badRepoErr"])
        self.assertIn("Build Kernel AOSPA #28", out["statusMsg"])
        self.assertIn("Build Kernel AOSP #65", out["statusMsg"])
        self.assertNotIn("Validate Builder", out["statusMsg"])
        self.assertNotIn("pages-build-deployment", out["statusMsg"])
        self.assertIn("Updated ", out["statusMsg"])
        self.assertEqual(out["lastMgrCalls"], ["answerCallbackQuery"])
        self.assertIn("At least 1 manager", out["lastMgrToast"])
        self.assertTrue(out["missingTokenAlert"]["show_alert"])
        self.assertIn("GH_TOKEN", out["missingTokenAlert"]["text"])

    def test_latest_rebuild_and_dryrun_commands_match_workflows(self) -> None:
        expected_repro_inputs = None
        expected_dry_inputs = None
        expected_dry_sources = None
        if BUILDER_ROOT is not None:
            repro_wf = (BUILDER_ROOT / ".github" / "workflows" / "reproduce.yml").read_text(encoding="utf-8")
            dry_wf = (BUILDER_ROOT / ".github" / "workflows" / "dry-run.yml").read_text(encoding="utf-8")
            expected_repro_inputs = set(validate_mod.section_inputs(repro_wf, "workflow_dispatch", "reproduce.yml"))
            expected_dry_inputs = set(validate_mod.section_inputs(dry_wf, "workflow_dispatch", "dry-run.yml"))
            expected_dry_sources = validate_mod.workflow_choice_options(dry_wf, "kernel_source")

        out = self.run_node(
            f"""
            import {{
              DRYRUN_SOURCES,
              parseRebuildCommand,
              parseDryRunCommand,
              summarizeLatestReleases,
            }} from '{WORKER.as_uri()}';

            const rbTag = parseRebuildCommand('marble-aospa-r25 susfs=stable manager=ksu kconfig=ntsync, mglru dry');
            const rbRun = parseRebuildCommand('12345678901 index=2');
            const rbBad = parseRebuildCommand('');

            const drAll = parseDryRunCommand('ksu susfs=stable droidspaces kconfig=ntsync, bbr');
            const drOne = parseDryRunCommand('aospa sukisu nomount=stable lto=full notg');
            const drBad = parseDryRunCommand('source=unknown');

            const sampleReleases = [
              {{
                tag_name: 'melt-seed',
                name: 'Melt Seed',
                draft: false,
                published_at: '2026-12-11T00:00:00Z',
                assets: [{{ name: 'Melt-marble-seed-glow-v5.3.zip', size: 17000000, browser_download_url: 'https://example.test/seed.zip' }}],
              }},
              {{
                tag_name: 'marble-aospa-r30',
                name: 'marble-AOSPA-kernelsu',
                draft: false,
                published_at: '2026-12-11T01:00:00Z',
                html_url: 'https://github.com/tekocheng/kernel-builder/releases/tag/marble-aospa-r30',
                body: 'SHA-256: `aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa` <!-- release-audit: {{"entries":[{{"source":"aospa-shadedark"}}]}} -->',
                assets: [
                  {{ name: 'restore-boot-marble.zip', size: 1500000, browser_download_url: 'https://example.test/restore.zip' }},
                  {{ name: 'marble-aospa-shadedark-kernelsu-20261211.zip', size: 23000000, browser_download_url: 'https://example.test/aospa.zip' }},
                ],
              }},
              {{
                tag_name: 'marble-melt-r10',
                name: 'Melt-marble-v5.3-ci',
                draft: false,
                published_at: '2026-12-10T10:00:00Z',
                html_url: 'https://github.com/tekocheng/kernel-builder/releases/tag/marble-melt-r10',
                body: 'Glow-Kernel-ci-20261210-abc.zip `bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb`',
                assets: [
                  {{ name: 'Glow-Kernel-ci-20261210-abc.zip', size: 25000000, browser_download_url: 'https://example.test/glow.zip' }},
                ],
              }},
              {{
                tag_name: 'draft-1',
                name: 'Draft',
                draft: true,
                published_at: '2026-12-11T02:00:00Z',
                assets: [],
              }},
            ];

            const latestAll = summarizeLatestReleases(sampleReleases, 'tekocheng/kernel-builder', '');
            const latestMelt = summarizeLatestReleases(sampleReleases, 'tekocheng/kernel-builder', 'glow');

            console.log(JSON.stringify({{
              drySources: DRYRUN_SOURCES,
              rbTag, rbRun, rbBad,
              drAll, drOne, drBad,
              latestAll, latestMelt,
            }}));
            """
        )

        if expected_dry_sources is not None:
            self.assertEqual(sorted(out["drySources"]), sorted(expected_dry_sources))
        self.assertEqual(out["rbTag"]["workflow"], "reproduce.yml")
        if expected_repro_inputs is not None:
            self.assertEqual(set(out["rbTag"]["inputs"].keys()), expected_repro_inputs)
        self.assertEqual(out["rbTag"]["inputs"]["release_tag"], "marble-aospa-r25")
        self.assertEqual(out["rbTag"]["inputs"]["override_susfs"], "stable")
        self.assertEqual(out["rbTag"]["inputs"]["override_manager"], "kernelsu")
        self.assertEqual(out["rbTag"]["inputs"]["override_extra_kconfig"], "ntsync, mglru")
        self.assertEqual(out["rbTag"]["inputs"]["dry_run"], "true")

        self.assertEqual(out["rbRun"]["inputs"]["run_id"], "12345678901")
        self.assertEqual(out["rbRun"]["inputs"]["release_tag"], "")
        self.assertEqual(out["rbRun"]["inputs"]["artifact_index"], "2")
        self.assertIn("error", out["rbBad"])

        self.assertEqual(out["drAll"]["workflow"], "dry-run.yml")
        if expected_dry_inputs is not None:
            self.assertEqual(set(out["drAll"]["inputs"].keys()), expected_dry_inputs)
        self.assertEqual(out["drAll"]["inputs"]["kernel_source"], "all")
        self.assertEqual(out["drAll"]["inputs"]["manager"], "kernelsu")
        self.assertEqual(out["drAll"]["inputs"]["droidspaces"], "true")
        self.assertEqual(out["drAll"]["inputs"]["send_telegram"], "true")

        self.assertEqual(out["drOne"]["inputs"]["kernel_source"], "aospa-shadedark")
        self.assertEqual(out["drOne"]["inputs"]["manager"], "sukisu-nova")
        self.assertEqual(out["drOne"]["inputs"]["nomount"], "stable")
        self.assertEqual(out["drOne"]["inputs"]["lto"], "full")
        self.assertEqual(out["drOne"]["inputs"]["send_telegram"], "false")
        self.assertIn("error", out["drBad"])

        self.assertIn("marble-aospa-shadedark-kernelsu-20261211.zip", out["latestAll"]["text"])
        self.assertNotIn("restore-boot-marble.zip", out["latestAll"]["text"])
        self.assertNotIn("melt-seed", out["latestAll"]["text"])
        self.assertNotIn("Draft", out["latestAll"]["text"])
        self.assertIn("aaaaaaaaaaaa", out["latestAll"]["text"])
        self.assertIn("Glow-Kernel-ci-20261210-abc.zip", out["latestAll"]["text"])
        self.assertIn("Glow-Kernel-ci-20261210-abc.zip", out["latestMelt"]["text"])
        self.assertNotIn("AOSPA", out["latestMelt"]["text"])
        self.assertEqual(out["latestMelt"]["reply_markup"]["inline_keyboard"][0][0]["callback_data"], "latest:r:glow")

    def test_audit_bot_regressions_403_fallback_long_sha256_and_rebuild_validation(self) -> None:
        out = self.run_node(
            f"""
            import worker, {{
              parseRebuildCommand,
              parseDryRunCommand,
              parseQuickCommand,
              summarizeLatestReleases,
            }} from '{WORKER.as_uri()}';

            // 1. /rebuild validation fixes
            const rbNone = parseRebuildCommand('tag1 manager=none');
            const rbTypo = parseRebuildCommand('tag1 manager=ksutypo');
            const rbSpaced = parseRebuildCommand('tag1 manager=ksu, ksu-next susfs=off override_extra_kconfig=ntsync, mglru');
            const drDs = parseDryRunCommand('los droidspaces=true');
            const aospEvox = parseQuickCommand('aosp', 'evox tc=AUTO tweaks');

            // 2. Long (>900 char) multi-ZIP release body SHA-256 extraction
            const pad = '| **Row** | ' + 'x'.repeat(120) + ' |\\n';
            const longBody =
              '### `first.zip`\\n' + pad.repeat(8) + '| **ZIP & SHA-256** | `1111111111111111111111111111111111111111111111111111111111111111` |\\n\\n' +
              '### `second.zip`\\n' + pad.repeat(8) + '| **ZIP & SHA-256** | `2222222222222222222222222222222222222222222222222222222222222222` |\\n';
            const longSum = summarizeLatestReleases([
              {{
                tag_name: 'marble-aospa-r50',
                name: 'marble-aospa-multi',
                draft: false,
                published_at: '2026-12-11T00:00:00Z',
                body: longBody,
                assets: [{{ name: 'second.zip', size: 20000000, browser_download_url: 'https://example.test/second.zip' }}],
              }},
            ], 'tekocheng/kernel-builder', 'aospa');

            // 3. /latest retries anonymously on HTTP 403 from Actions-only PAT
            const fetchAuths = [];
            let tgReply = '';
            globalThis.fetch = async (url, init) => {{
              const u = String(url);
              if (u.includes('/releases?per_page=100')) {{
                const hasAuth = Boolean(init && init.headers && init.headers.Authorization);
                fetchAuths.push(hasAuth);
                if (hasAuth) return new Response('Forbidden', {{ status: 403 }});
                return new Response(JSON.stringify([
                  {{
                    tag_name: 'marble-aospa-r51',
                    name: 'marble-aospa-ksu',
                    draft: false,
                    published_at: '2026-12-11T00:00:00Z',
                    body: '',
                    assets: [{{ name: 'marble-aospa-shadedark-kernelsu-20261211.zip', size: 20000000, browser_download_url: 'https://example.test/a.zip' }}],
                  }},
                ]), {{ status: 200 }});
              }}
              if (u.includes('/sendMessage')) {{
                tgReply = JSON.parse(init.body).text;
              }}
              return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
            }};
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/latest' }} }}),
            }}), {{
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'github_pat_actions_only',
            }});

            console.log(JSON.stringify({{ rbNone, rbTypo, rbSpaced, drDs, aospEvox, longSum, fetchAuths, tgReply }}));
            """
        )
        self.assertIn("error", out["rbNone"])
        self.assertIn("error", out["rbTypo"])
        self.assertEqual(out["rbSpaced"]["inputs"]["override_manager"], "kernelsu,kernelsu-next")
        self.assertEqual(out["rbSpaced"]["inputs"]["override_susfs"], "none")
        self.assertEqual(out["rbSpaced"]["inputs"]["override_extra_kconfig"], "ntsync, mglru")
        self.assertEqual(out["drDs"]["inputs"]["kernel_source"], "lineage")
        self.assertEqual(out["drDs"]["inputs"]["droidspaces"], "true")
        self.assertEqual(out["aospEvox"]["inputs"]["kernel_source"], "evolutionx")
        self.assertEqual(out["aospEvox"]["inputs"]["toolchain"], "auto")
        self.assertEqual(out["aospEvox"]["inputs"]["post_boot_tweaks"], "true")
        self.assertIn("222222222222", out["longSum"]["text"])
        self.assertNotIn("111111111111", out["longSum"]["text"])
        self.assertEqual(out["fetchAuths"], [True, False])
        self.assertIn("marble-aospa-shadedark-kernelsu-20261211.zip", out["tgReply"])

    def test_deploy_bot_workflow_and_wrangler_config(self) -> None:
        wf_path = ROOT / ".github" / "workflows" / "deploy-bot.yml"
        wrangler_path = ROOT / "bot" / "wrangler.toml"
        self.assertTrue(wf_path.is_file(), "deploy-bot.yml must exist")
        self.assertTrue(wrangler_path.is_file(), "bot/wrangler.toml must exist")

        wf_text = wf_path.read_text(encoding="utf-8")
        wrangler_text = wrangler_path.read_text(encoding="utf-8")

        self.assertIn("node --check bot/worker.js", wf_text)
        self.assertIn("tests/test_telegram_bot_worker.py", wf_text)
        self.assertIn("CLOUDFLARE_API_TOKEN", wf_text)
        self.assertIn("CLOUDFLARE_ACCOUNT_ID", wf_text)
        self.assertIn("--keep-vars", wf_text)
        # Admin DM only: never pass public channel TELEGRAM_CHAT_ID to bot deploy notifications.
        self.assertNotIn("TELEGRAM_CHAT_ID", wf_text)
        self.assertIn("TELEGRAM_ADMIN_CHAT_ID", wf_text)

        self.assertIn('main = "worker.js"', wrangler_text)
        self.assertIn("preview_urls = false", wrangler_text)
        self.assertIn("[triggers]", wrangler_text)
        self.assertIn('crons = ["17 */2 * * *"]', wrangler_text)
        # Avoid [vars] in wrangler.toml so dashboard Secret/Text bindings never collide on deploy.
        self.assertNotIn("[vars]", wrangler_text)

    def test_quick_command_source_aliases_booleans_and_pzqqt_omits_tweaks(self) -> None:
        out = self.run_node(
            f"""
            import {{
              parseQuickCommand,
              parseDryRunCommand,
              renderMenu,
              applyStateAction,
              decodeState,
              buildWorkflowPayload,
            }} from {json.dumps(WORKER.as_uri())};

            const aospKeyAlias = parseQuickCommand('aosp', 'source=evox droidspaces=yes draft=yes hash=no');
            const aospLosAlias = parseQuickCommand('aosp', 'source=los tweaks=yes');
            const dryEvox = parseDryRunCommand('source=evolution-x ksu');
            const dryPix = parseDryRunCommand('pixel-os ksu');
            const zState = applyStateAction(decodeState('z:ml101:0').state, 'tw');
            const zMenu = renderMenu(zState);
            const zPayload = buildWorkflowPayload(zState);
            const meltTweaksErr = parseQuickCommand('melt', 'tweaks');
            const bouquetTweaksErr = parseQuickCommand('bouquet', 'post_boot_tweaks=true');

            console.log(JSON.stringify({{
              aospKeyAlias,
              aospLosAlias,
              dryEvox,
              dryPix,
              zMenuText: zMenu.text,
              zButtons: zMenu.reply_markup.inline_keyboard.flat().map((b) => b.text),
              zPayload,
              meltTweaksErr,
              bouquetTweaksErr,
            }}));
            """
        )
        self.assertEqual(out["aospKeyAlias"]["inputs"]["kernel_source"], "evolutionx")
        self.assertEqual(out["aospKeyAlias"]["inputs"]["droidspaces"], "true")
        self.assertEqual(out["aospKeyAlias"]["inputs"]["draft_release"], "true")
        self.assertEqual(out["aospKeyAlias"]["inputs"]["uname_hash"], "false")
        self.assertEqual(out["aospLosAlias"]["inputs"]["kernel_source"], "lineage")
        self.assertEqual(out["aospLosAlias"]["inputs"]["post_boot_tweaks"], "true")
        self.assertEqual(out["dryEvox"]["inputs"]["kernel_source"], "evolutionx")
        self.assertEqual(out["dryPix"]["inputs"]["kernel_source"], "pixelos")
        self.assertNotIn("Tweaks:", out["zMenuText"])
        self.assertFalse(any("Tweaks" in b for b in out["zButtons"]))
        self.assertNotIn("post_boot_tweaks", out["zPayload"]["inputs"])
        self.assertIn("error", out["meltTweaksErr"])
        self.assertIn("error", out["bouquetTweaksErr"])

    def test_presets_parity_and_end_to_end_dispatch(self) -> None:
        cfg_presets = (
            json.loads((BUILDER_ROOT / "config" / "presets.json").read_text(encoding="utf-8"))["presets"]
            if BUILDER_ROOT is not None
            else None
        )
        out = self.run_node(
            f"""
            import worker, {{
              BUILD_PRESETS,
              renderPresetsMenu,
              renderPresetConfirm,
            }} from {json.dumps(WORKER.as_uri())};

            const menu = renderPresetsMenu();
            const confirm = renderPresetConfirm('aospa-gaming');
            const callbacks = [];
            for (const view of [menu, confirm]) {{
              for (const row of view.reply_markup.inline_keyboard) {{
                for (const btn of row) {{
                  if (btn.callback_data) callbacks.push(btn.callback_data);
                }}
              }}
            }}

            const calls = [];
            globalThis.fetch = async (url, init) => {{
              calls.push({{ url: String(url), method: (init && init.method) || 'GET', body: init && init.body ? JSON.parse(init.body) : null }});
              if (String(url).includes('/dispatches')) return new Response(null, {{ status: 204 }});
              return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
            }};

            const env = {{
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
            }};

            // /presets command
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/presets' }} }}),
            }}), env);

            // /preset unknown command
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/preset nope' }} }}),
            }}), env);

            // Callback preset:go:aospa-gaming dispatches build-aospa.yml
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{
                callback_query: {{
                  id: 'cb_preset',
                  from: {{ id: 777 }},
                  message: {{ chat: {{ id: 777 }}, message_id: 22 }},
                  data: 'preset:go:aospa-gaming',
                }},
              }}),
            }}), env);

            console.log(JSON.stringify({{ presets: BUILD_PRESETS, callbacks, calls }}));
            """
        )

        if cfg_presets is not None:
            self.assertEqual(out["presets"], cfg_presets)
        for cb in out["callbacks"]:
            self.assertLessEqual(len(cb.encode("utf-8")), 64, cb)

        unknown_msg = next(c["body"]["text"] for c in out["calls"] if "/sendMessage" in c["url"] and "Unknown preset" in c["body"]["text"])
        self.assertIn("aospa-daily", unknown_msg)

        dispatch_call = next(c for c in out["calls"] if "/dispatches" in c["url"])
        self.assertIn("/workflows/build-aospa.yml/dispatches", dispatch_call["url"])
        self.assertEqual(dispatch_call["body"]["inputs"]["lto"], "full")
        self.assertEqual(dispatch_call["body"]["inputs"]["extra_kconfig"], "ntsync, mglru")

    def test_ops_and_health_match_workflows_and_work_end_to_end(self) -> None:
        wf_names = set()
        declared_ops_inputs = {}
        wf_texts = {}
        tg_repo_wfs = {"news-feed.yml", "promote-kernelab.yml"}
        builder_ops_wfs = {
            "check-updates.yml",
            "auto-build.yml",
            "cleanup.yml",
            "clean-releases.yml",
            "weekly-digest.yml",
            "preflight.yml",
            "channel-manager.yml",
            "state-backup.yml",
        }
        for wf_file in (ROOT / ".github" / "workflows").glob("*.yml"):
            txt = wf_file.read_text(encoding="utf-8")
            for ln in txt.splitlines():
                if ln.startswith("name:"):
                    wf_names.add(ln.split(":", 1)[1].strip().strip('"').strip("'"))
                    break
            if wf_file.name in tg_repo_wfs:
                wf_texts[wf_file.name] = txt
                declared_ops_inputs[wf_file.name] = set(
                    validate_mod.section_inputs(txt, "workflow_dispatch", wf_file.name)
                )
        if BUILDER_ROOT is not None:
            for wf_file in (BUILDER_ROOT / ".github" / "workflows").glob("*.yml"):
                txt = wf_file.read_text(encoding="utf-8")
                for ln in txt.splitlines():
                    if ln.startswith("name:"):
                        wf_names.add(ln.split(":", 1)[1].strip().strip('"').strip("'"))
                        break
                if wf_file.name in builder_ops_wfs:
                    wf_texts[wf_file.name] = txt
                    declared_ops_inputs[wf_file.name] = set(
                        validate_mod.section_inputs(txt, "workflow_dispatch", wf_file.name)
                    )

        out = self.run_node(
            f"""
            import worker, {{
              OPS_ACTIONS,
              HEALTH_WORKFLOW_NAMES,
              renderOpsMenu,
              renderOpsConfirm,
              summarizeHealth,
            }} from {json.dumps(WORKER.as_uri())};

            const opsMenu = renderOpsMenu();
            const opsConfirm = renderOpsConfirm('cleanup-dry');
            const callbacks = [];
            for (const view of [opsMenu, opsConfirm]) {{
              for (const row of view.reply_markup.inline_keyboard) {{
                for (const btn of row) {{
                  if (btn.callback_data) callbacks.push(btn.callback_data);
                }}
              }}
            }}

            const calls = [];
            globalThis.fetch = async (url, init) => {{
              const u = String(url);
              calls.push({{ url: u, method: (init && init.method) || 'GET', body: init && init.body ? JSON.parse(init.body) : null }});
              if (u.includes('/dispatches')) return new Response(null, {{ status: 204 }});
              if (u.includes('/actions/runs?')) {{
                return new Response(JSON.stringify({{
                  workflow_runs: [
                    {{ id: 101, name: 'Smart Auto-Build', run_number: 12, status: 'completed', conclusion: 'success', updated_at: '2026-12-11T06:05:00Z' }},
                    {{ id: 102, name: 'Check SUSFS Stable Updates', run_number: 44, status: 'completed', conclusion: 'failure', updated_at: '2026-12-11T05:02:00Z' }},
                    {{ id: 103, name: 'Deploy Telegram Bot', run_number: 5, status: 'completed', conclusion: 'success', updated_at: '2026-12-11T10:00:00Z' }},
                  ],
                }}), {{ status: 200 }});
              }}
              if (u.includes('/rate_limit')) {{
                return new Response(JSON.stringify({{
                  resources: {{ core: {{ remaining: 4950, limit: 5000, reset: 1796990400 }} }},
                }}), {{ status: 200 }});
              }}
              return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
            }};

            const env = {{
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
            }};

            // /health command
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/health' }} }}),
            }}), env);

            // Callback ops:go:digest-admin dispatches weekly-digest.yml
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{
                callback_query: {{
                  id: 'cb_ops',
                  from: {{ id: 777 }},
                  message: {{ chat: {{ id: 777 }}, message_id: 33 }},
                  data: 'ops:go:digest-admin',
                }},
              }}),
            }}), env);

            console.log(JSON.stringify({{ ops: OPS_ACTIONS, healthNames: HEALTH_WORKFLOW_NAMES, callbacks, calls }}));
            """
        )

        if BUILDER_ROOT is not None:
            for name in out["healthNames"]:
                self.assertIn(name, wf_names, f"HEALTH_WORKFLOW_NAMES entry not found in workflows: {name}")

        for op in out["ops"]:
            wf = op["workflow"]
            if wf in declared_ops_inputs:
                unknown = sorted(set(op["inputs"].keys()) - declared_ops_inputs[wf])
                self.assertEqual(unknown, [], f"{wf} undeclared inputs in OPS_ACTIONS: {unknown}")
                for k, v in op["inputs"].items():
                    self.assertIsInstance(v, str)
                    choices = validate_mod.workflow_choice_options(wf_texts[wf], k)
                    if choices:
                        self.assertIn(v, choices, f"{wf} {k}={v!r} not in {choices}")
            elif BUILDER_ROOT is not None:
                self.fail(f"{wf} not found in declared_ops_inputs")

        for cb in out["callbacks"]:
            self.assertLessEqual(len(cb.encode("utf-8")), 64, cb)

        health_msg = next(c["body"]["text"] for c in out["calls"] if "/sendMessage" in c["url"] and "System Health" in c["body"]["text"])
        self.assertIn("Smart Auto-Build", health_msg)
        self.assertIn("<code>OK</code>", health_msg)
        self.assertIn("<code>FAIL</code>", health_msg)
        self.assertIn("4950/5000", health_msg)

        ops_dispatch = next(c for c in out["calls"] if "/dispatches" in c["url"])
        self.assertIn("/workflows/weekly-digest.yml/dispatches", ops_dispatch["url"])
        self.assertEqual(ops_dispatch["body"]["inputs"]["target"], "admin")
        self.assertEqual(ops_dispatch["body"]["inputs"]["dry_run"], "false")

    def test_logs_diagnostics_and_status_logs_button(self) -> None:
        out = self.run_node(
            f"""
            import worker, {{ summarizeRunLogs }} from {json.dumps(WORKER.as_uri())};

            const calls = [];
            globalThis.fetch = async (url, init) => {{
              const u = String(url);
              calls.push({{ url: u, method: (init && init.method) || 'GET', body: init && init.body ? JSON.parse(init.body) : null }});
              if (u.includes('/actions/runs?per_page=30&status=completed')) {{
                return new Response(JSON.stringify({{
                  workflow_runs: [
                    {{ id: 5001, name: 'Build Kernel AOSPA', run_number: 40, status: 'completed', conclusion: 'success' }},
                    {{ id: 5000, name: 'Build Kernel AOSP', run_number: 39, status: 'completed', conclusion: 'failure', updated_at: '2026-12-11T08:12:00Z', html_url: 'https://github.com/tekocheng/kernel-builder/actions/runs/5000' }},
                  ],
                }}), {{ status: 200 }});
              }}
              if (u.includes('/actions/runs?per_page=25')) {{
                return new Response(JSON.stringify({{
                  workflow_runs: [
                    {{ id: 5000, name: 'Build Kernel AOSP', run_number: 39, status: 'completed', conclusion: 'failure' }},
                  ],
                }}), {{ status: 200 }});
              }}
              if (u.includes('/actions/runs/5000/jobs')) {{
                return new Response(JSON.stringify({{
                  jobs: [
                    {{
                      id: 9001,
                      name: 'Build (marble / kernelsu-next)',
                      conclusion: 'failure',
                      started_at: '2026-12-11T08:00:00Z',
                      completed_at: '2026-12-11T08:12:00Z',
                      steps: [
                        {{ number: 4, name: 'Apply SUSFS', conclusion: 'success' }},
                        {{ number: 5, name: 'Compile kernel', conclusion: 'failure' }},
                      ],
                    }},
                  ],
                }}), {{ status: 200 }});
              }}
              if (u.includes('/check-runs/9001/annotations')) {{
                return new Response(JSON.stringify([
                  {{ annotation_level: 'failure', message: 'Process completed with exit code 2.' }},
                  {{ annotation_level: 'failure', message: 'fs/susfs.c:123: error: undeclared identifier <foo>' }},
                ]), {{ status: 200 }});
              }}
              return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
            }};

            const env = {{
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
            }};

            // /logs without args inspects latest failed run #5000
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/logs' }} }}),
            }}), env);

            // /logs bad-arg returns format help
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/logs abc' }} }}),
            }}), env);

            // /status shows Logs #39 button for failed run
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/status' }} }}),
            }}), env);

            const sentMsgs = calls.filter((c) => c.url.includes('/sendMessage')).map((c) => c.body);
            console.log(JSON.stringify({{ sentMsgs }}));
            """
        )

        logs_msg = out["sentMsgs"][0]
        self.assertIn("Build Kernel AOSP #39", logs_msg["text"])
        self.assertIn("Step #5: Compile kernel", logs_msg["text"])
        self.assertIn("fs/susfs.c:123: error: undeclared identifier &lt;foo&gt;", logs_msg["text"])
        self.assertNotIn("Process completed with exit code 2", logs_msg["text"])

        bad_msg = out["sentMsgs"][1]
        self.assertIn("/logs [run_id]", bad_msg["text"])

        status_msg = out["sentMsgs"][2]
        cbs = [btn.get("callback_data") for row in status_msg["reply_markup"]["inline_keyboard"] for btn in row]
        self.assertIn("logs:5000", cbs)

    def test_releases_filter_and_one_tap_rebuild_callbacks(self) -> None:
        out = self.run_node(
            f"""
            import worker, {{ summarizeRomReleases }} from {json.dumps(WORKER.as_uri())};

            const sampleReleases = [
              {{ id: 1001, tag_name: 'melt-seed', name: 'Melt Seed', draft: false, published_at: '2026-12-11T00:00:00Z', assets: [] }},
              {{ id: 1002, tag_name: 'draft-tag', name: 'Draft', draft: true, published_at: '2026-12-11T01:00:00Z', assets: [] }},
              {{
                id: 2001,
                tag_name: 'marble-aospa-r55-very-long-tag-name-that-would-exceed-callback-limits-if-embedded',
                name: 'marble AOSPA r55',
                draft: false,
                published_at: '2026-12-11T09:00:00Z',
                body: '<!-- release-audit: {{"entries":[{{"source":"aospa-shadedark"}}]}} -->',
                assets: [{{ name: 'marble-aospa-shadedark-kernelsu-next-20261211.zip', size: 22000000 }}],
              }},
              {{
                id: 2002,
                tag_name: 'marble-melt-r12',
                name: 'Glow-Kernel-ci-20261210',
                draft: false,
                published_at: '2026-12-10T09:00:00Z',
                body: '',
                assets: [{{ name: 'Glow-Kernel-ci-20261210.zip', size: 24000000 }}],
              }},
            ];

            const allView = summarizeRomReleases(sampleReleases, 'tekocheng/kernel-builder', '');
            const aospaView = summarizeRomReleases(sampleReleases, 'tekocheng/kernel-builder', 'aospa');
            const callbacks = [];
            for (const view of [allView, aospaView]) {{
              for (const row of view.reply_markup.inline_keyboard) {{
                for (const btn of row) {{
                  if (btn.callback_data) callbacks.push(btn.callback_data);
                }}
              }}
            }}

            const calls = [];
            globalThis.fetch = async (url, init) => {{
              const u = String(url);
              calls.push({{ url: u, method: (init && init.method) || 'GET', body: init && init.body ? JSON.parse(init.body) : null }});
              if (u.includes('/releases/2001')) {{
                return new Response(JSON.stringify(sampleReleases[2]), {{ status: 200 }});
              }}
              if (u.includes('/dispatches')) return new Response(null, {{ status: 204 }});
              return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
            }};

            const env = {{
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
            }};

            // Confirm screen via rel:ask:2001
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{
                callback_query: {{
                  id: 'cb_rel_ask',
                  from: {{ id: 777 }},
                  message: {{ chat: {{ id: 777 }}, message_id: 40 }},
                  data: 'rel:ask:2001',
                }},
              }}),
            }}), env);

            // Dispatch reproduce.yml via rel:go:2001
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{
                callback_query: {{
                  id: 'cb_rel_go',
                  from: {{ id: 777 }},
                  message: {{ chat: {{ id: 777 }}, message_id: 40 }},
                  data: 'rel:go:2001',
                }},
              }}),
            }}), env);

            console.log(JSON.stringify({{ allView, aospaView, callbacks, calls }}));
            """
        )

        self.assertNotIn("melt-seed", out["allView"]["text"])
        self.assertNotIn("draft-tag", out["allView"]["text"])
        self.assertIn("marble-aospa-r55", out["aospaView"]["text"])
        self.assertNotIn("marble-melt-r12", out["aospaView"]["text"])
        for cb in out["callbacks"]:
            self.assertLessEqual(len(cb.encode("utf-8")), 64, cb)
        self.assertIn("rel:ask:2001", out["callbacks"])

        dispatch_call = next(c for c in out["calls"] if "/dispatches" in c["url"])
        self.assertIn("/workflows/reproduce.yml/dispatches", dispatch_call["url"])
        self.assertEqual(
            dispatch_call["body"]["inputs"]["release_tag"],
            "marble-aospa-r55-very-long-tag-name-that-would-exceed-callback-limits-if-embedded",
        )

    def test_worker_contains_zero_emojis(self) -> None:
        import re

        emoji_re = re.compile(r"[\U0001F000-\U0001FAFF\u2139\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")
        files = [WORKER, *sorted((ROOT / "bot" / "src").glob("*.js"))]
        matches = []
        for path in files:
            text = path.read_text(encoding="utf-8")
            for i, line in enumerate(text.splitlines(), 1):
                if emoji_re.search(line):
                    matches.append(f"{path.name}:{i}: {line.strip()}")
        self.assertEqual(matches, [], "bot/worker.js and bot/src/*.js must not contain emojis:\n" + "\n".join(matches))

    def test_aospa_lkm_command_menu_and_workflow_parity(self) -> None:
        lkm_cfg = (
            json.loads((BUILDER_ROOT / "config" / "aospa-lkm.json").read_text(encoding="utf-8"))
            if BUILDER_ROOT is not None
            else None
        )
        declared_lkm_inputs = None
        if BUILDER_ROOT is not None:
            lkm_wf = (BUILDER_ROOT / ".github" / "workflows" / "build-aospa-lkm.yml").read_text(encoding="utf-8")
            declared_lkm_inputs = set(validate_mod.section_inputs(lkm_wf, "workflow_dispatch", "build-aospa-lkm.yml"))

        out = self.run_node(
            f"""
            import worker, {{
              LKM_BRANCHES,
              LKM_VARIANTS,
              parseLkmCommand,
              decodeState,
              applyStateAction,
              encodeState,
              renderMenu,
              buildWorkflowPayload,
            }} from {json.dumps(WORKER.as_uri())};

            const cmdOk = parseLkmCommand('ksu-next branch=beryl ref=5.10.272-beryl-1111111111-m22222222-d33333333 draft');
            const cmdNmOnly = parseLkmCommand('nomount-only');
            const cmdBadNm = parseLkmCommand('nomount-only nomount=false');
            const cmdBadRef = parseLkmCommand('all ksu_ref=v1.0.0');

            // Interactive state cycle & NoMount-only lock
            const dec = decodeState('l:0:5:10'); // calcite, NoMount-only, nm=1, dr=0
            const nmLocked = applyStateAction(dec.state, 'nm');
            const lkmMenu = renderMenu(dec.state);
            const lkmPayload = buildWorkflowPayload(dec.state);
            const callbacks = lkmMenu.reply_markup.inline_keyboard.flat().map((b) => b.callback_data).filter(Boolean);

            const calls = [];
            globalThis.fetch = async (url, init) => {{
              calls.push({{ url: String(url), method: (init && init.method) || 'GET', body: init && init.body ? JSON.parse(init.body) : null }});
              if (String(url).includes('/dispatches')) return new Response(null, {{ status: 204 }});
              return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
            }};

            const env = {{
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
            }};

            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/lkm sukisu branch=calcite nomount=true' }} }}),
            }}), env);

            console.log(JSON.stringify({{
              branches: LKM_BRANCHES,
              variants: LKM_VARIANTS,
              cmdOk,
              cmdNmOnly,
              cmdBadNm,
              cmdBadRef,
              nmLocked,
              lkmPayload,
              callbacks,
              calls,
            }}));
            """
        )

        if lkm_cfg is not None:
            self.assertEqual(out["branches"], lkm_cfg["branches"])
            self.assertEqual(out["variants"], [*lkm_cfg["variants"].keys(), "NoMount-only", "All"])
        self.assertNotIn("error", out["cmdOk"])
        self.assertEqual(out["cmdOk"]["workflow"], "build-aospa-lkm.yml")
        if declared_lkm_inputs is not None:
            self.assertEqual(set(out["cmdOk"]["inputs"].keys()) - declared_lkm_inputs, set())
        self.assertEqual(out["cmdOk"]["inputs"]["source_branch"], "beryl")
        self.assertEqual(out["cmdOk"]["inputs"]["ksu_variant"], "KernelSU-Next")
        self.assertEqual(out["cmdOk"]["inputs"]["draft_release"], "true")
        self.assertEqual(out["cmdNmOnly"]["inputs"]["ksu_variant"], "NoMount-only")
        self.assertEqual(out["cmdNmOnly"]["inputs"]["include_nomount"], "true")
        self.assertIn("error", out["cmdBadNm"])
        self.assertIn("error", out["cmdBadRef"])
        self.assertEqual(out["nmLocked"]["nm"], 1)
        self.assertEqual(out["lkmPayload"]["workflow"], "build-aospa-lkm.yml")
        for cb in out["callbacks"]:
            self.assertLessEqual(len(cb.encode("utf-8")), 64, cb)

        dispatch_call = next(c for c in out["calls"] if "/dispatches" in c["url"])
        self.assertIn("/workflows/build-aospa-lkm.yml/dispatches", dispatch_call["url"])
        self.assertEqual(dispatch_call["body"]["inputs"]["ksu_variant"], "SukiSU-Nova")
        self.assertEqual(dispatch_call["body"]["inputs"]["include_nomount"], "true")

    def test_diff_command_parsing_audit_comparison_and_callbacks(self) -> None:
        out = self.run_node(
            f"""
            import worker, {{
              parseDiffCommand,
              selectReleasesForDiff,
              formatReleaseDiff,
              summarizeRomReleases,
            }} from '{WORKER.as_uri()}';

            const pEmpty = parseDiffCommand('');
            const pRom = parseDiffCommand('aospa');
            const pTags = parseDiffCommand('marble-aospa-r10 marble-aospa-r11');
            const pBad = parseDiffCommand('a b c');

            const auditOld = {{
              v: 1,
              device: 'marble',
              source: 'aospa-shadedark',
              kernel_repo: 'aospa-shadedark/android_kernel_xiaomi_sm8450',
              kernel_commit: '1111222233334444',
              entries: [{{
                key: 'aospa-shadedark/kernelsu',
                image_size_bytes: 40 * 1024 * 1024,
                modules_count: 10,
                lto: 'full',
                cfi: 'y',
                ksu: 'y',
                susfs: 'y',
                tracked: {{ KSU: 'y', KSU_SUSFS: 'y', NTSYNC: 'y', LRU_GEN: 'y' }},
              }}],
            }};
            const auditNew = {{
              v: 1,
              device: 'marble',
              source: 'aospa-shadedark',
              kernel_repo: 'aospa-shadedark/android_kernel_xiaomi_sm8450',
              kernel_commit: 'aaaabbbbccccdddd',
              entries: [{{
                key: 'aospa-shadedark/kernelsu',
                image_size_bytes: 43 * 1024 * 1024,
                modules_count: 10,
                lto: 'thin',
                cfi: 'y',
                ksu: 'y',
                susfs: 'y',
                tracked: {{ KSU: 'y', KSU_SUSFS: 'y', LRU_GEN: 'y', EXFAT_FS: 'y' }},
              }}],
            }};

            const rels = [
              {{
                id: 502,
                tag_name: 'marble-aospa-r11',
                draft: false,
                published_at: '2026-12-12T00:00:00Z',
                html_url: 'https://github.com/tekocheng/kernel-builder/releases/tag/marble-aospa-r11',
                body: `Notes\\n<!-- release-audit:${{JSON.stringify(auditNew)}} -->`,
                assets: [{{ name: 'marble-aospa-r11.zip', size: 42000000 }}],
              }},
              {{
                id: 501,
                tag_name: 'marble-aospa-r10',
                draft: false,
                published_at: '2026-12-10T00:00:00Z',
                html_url: 'https://github.com/tekocheng/kernel-builder/releases/tag/marble-aospa-r10',
                body: `Notes\\n<!-- release-audit:${{JSON.stringify(auditOld)}} -->`,
                assets: [{{ name: 'marble-aospa-r10.zip', size: 40000000 }}],
              }},
            ];

            const picked = selectReleasesForDiff(rels, 'aospa');
            const diffView = formatReleaseDiff(picked.older, picked.newer, 'tekocheng/kernel-builder', 'aospa');
            const relsView = summarizeRomReleases(rels, 'tekocheng/kernel-builder', 'aospa');
            const callbacks = [];
            for (const v of [diffView, relsView]) {{
              for (const row of v.reply_markup.inline_keyboard) {{
                for (const btn of row) {{
                  if (btn.callback_data) callbacks.push(btn.callback_data);
                }}
              }}
            }}

            const calls = [];
            globalThis.fetch = async (url, init) => {{
              const u = String(url);
              calls.push({{ url: u, method: (init && init.method) || 'GET', body: init && init.body ? JSON.parse(init.body) : null }});
              if (u.includes('/releases?per_page=100')) {{
                return new Response(JSON.stringify(rels), {{ status: 200 }});
              }}
              if (u.includes('/releases/tags/marble-aospa-r10')) {{
                return new Response(JSON.stringify(rels[1]), {{ status: 200 }});
              }}
              if (u.includes('/releases/tags/marble-aospa-r11')) {{
                return new Response(JSON.stringify(rels[0]), {{ status: 200 }});
              }}
              return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
            }};

            const env = {{
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
            }};

            // Test /diff <tag1> <tag2>
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{
                message: {{
                  from: {{ id: 777 }},
                  chat: {{ id: 777 }},
                  text: '/diff marble-aospa-r10 marble-aospa-r11',
                }},
              }}),
            }}), env);

            // Test diff:f:aospa callback
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{
                callback_query: {{
                  id: 'cb_diff',
                  from: {{ id: 777 }},
                  message: {{ chat: {{ id: 777 }}, message_id: 55 }},
                  data: 'diff:f:aospa',
                }},
              }}),
            }}), env);

            console.log(JSON.stringify({{ pEmpty, pRom, pTags, pBad, diffView, callbacks, calls }}));
            """
        )

        self.assertEqual(out["pEmpty"], {"mode": "latest", "filter": ""})
        self.assertEqual(out["pRom"], {"mode": "latest", "filter": "aospa"})
        self.assertEqual(out["pTags"], {"mode": "tags", "olderTag": "marble-aospa-r10", "newerTag": "marble-aospa-r11"})
        self.assertIn("error", out["pBad"])

        txt = out["diffView"]["text"]
        self.assertIn("Release Diff — AOSPA", txt)
        self.assertIn("<code>111122223333</code> -&gt; <code>aaaabbbbcccc</code>", txt)
        self.assertIn("Image 40.0 MiB -&gt; 43.0 MiB (+3.00 MiB)", txt)
        self.assertIn("+CONFIG_EXFAT_FS=y", txt)
        self.assertIn("-CONFIG_NTSYNC", txt)
        self.assertIn("[WARN] aospa-shadedark/kernelsu: Image size changed by +3.00 MiB", txt)
        self.assertIn("[WARN] aospa-shadedark/kernelsu: LTO downgraded (full -&gt; thin)", txt)
        self.assertIn("[WARN] aospa-shadedark/kernelsu: Feature dropped: CONFIG_NTSYNC (was y)", txt)

        self.assertIn("diff:f:aospa", out["callbacks"])
        for cb in out["callbacks"]:
            self.assertLessEqual(len(cb.encode("utf-8")), 64, cb)

        send_calls = [c for c in out["calls"] if "/sendMessage" in c["url"]]
        edit_calls = [c for c in out["calls"] if "/editMessageText" in c["url"]]
        self.assertEqual(len(send_calls), 1)
        self.assertIn("Release Diff — AOSPA", send_calls[0]["body"]["text"])
        self.assertEqual(len(edit_calls), 1)
        self.assertIn("Release Diff — AOSPA", edit_calls[0]["body"]["text"])

    def test_stats_and_check_commands_and_callbacks(self) -> None:
        out = self.run_node(
            f"""
            import worker, {{
              renderRootMenu,
              renderCheckCommandMessage,
              summarizeBuildStats,
            }} from '{WORKER.as_uri()}';

            const root = renderRootMenu();
            const checkView = renderCheckCommandMessage();

            const runs = [
              {{
                name: 'Build Kernel AOSPA',
                status: 'completed',
                conclusion: 'success',
                run_started_at: '2026-12-12T01:00:00Z',
                updated_at: '2026-12-12T01:15:00Z',
              }},
              {{
                name: 'Build Kernel AOSPA',
                status: 'completed',
                conclusion: 'success',
                run_started_at: '2026-12-11T01:00:00Z',
                updated_at: '2026-12-11T01:25:00Z',
              }},
              {{
                name: 'Build Kernel AOSPA',
                status: 'completed',
                conclusion: 'failure',
                run_started_at: '2026-12-10T01:00:00Z',
                updated_at: '2026-12-10T01:05:00Z',
              }},
              {{
                name: 'Build Kernel AOSPA',
                status: 'completed',
                conclusion: 'cancelled',
                run_started_at: '2026-12-09T01:00:00Z',
                updated_at: '2026-12-09T01:02:00Z',
              }},
              {{
                name: 'Build AOSPA LKM',
                status: 'completed',
                conclusion: 'success',
                run_started_at: '2026-12-12T02:00:00Z',
                updated_at: '2026-12-12T02:10:00Z',
              }},
              {{
                name: 'Validate Builder',
                status: 'completed',
                conclusion: 'success',
                run_started_at: '2026-12-12T03:00:00Z',
                updated_at: '2026-12-12T03:01:00Z',
              }},
            ];

            const makeAuditRel = (tag, src, imgBytes, hitPct, durSec) => ({{
              tag_name: tag,
              draft: false,
              published_at: '2026-12-12T00:00:00Z',
              body: `<!-- release-audit:${{JSON.stringify({{
                v: 1,
                device: 'marble',
                source: src,
                entries: [{{
                  key: `${{src}}/kernelsu`,
                  image_size_bytes: imgBytes,
                  ccache_hit_rate_pct: hitPct,
                  duration_seconds: durSec,
                }}],
              }})}} -->`,
            }});

            const releases = [
              makeAuditRel('marble-aospa-r12', 'aospa-shadedark', 41 * 1024 * 1024, 35.0, 900),
              makeAuditRel('marble-aospa-r11', 'aospa-shadedark', 40 * 1024 * 1024, 82.0, 600),
            ];

            const statsAll = summarizeBuildStats(runs, releases, 'tekocheng/kernel-builder', '');
            const statsAospa = summarizeBuildStats(runs, releases, 'tekocheng/kernel-builder', 'aospa');
            const statsEmpty = summarizeBuildStats([], [], 'tekocheng/kernel-builder', 'nonexistent');

            const callbacks = [];
            for (const v of [root, checkView, statsAll, statsAospa]) {{
              for (const row of v.reply_markup.inline_keyboard) {{
                for (const btn of row) {{
                  if (btn.callback_data) callbacks.push(btn.callback_data);
                }}
              }}
            }}

            const calls = [];
            globalThis.fetch = async (url, init) => {{
              const u = String(url);
              calls.push({{ url: u, method: (init && init.method) || 'GET', body: init && init.body ? JSON.parse(init.body) : null }});
              if (u.includes('/actions/runs')) {{
                return new Response(JSON.stringify({{ workflow_runs: runs }}), {{ status: 200 }});
              }}
              if (u.includes('/releases?per_page=30')) {{
                return new Response(JSON.stringify(releases), {{ status: 200 }});
              }}
              return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
            }};

            const env = {{
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
            }};

            // /check command
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{
                message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/check' }},
              }}),
            }}), env);

            // /stats aospa command
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{
                message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/stats aospa' }},
              }}),
            }}), env);

            // stats:f:lkm callback
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{
                callback_query: {{
                  id: 'cb_stats',
                  from: {{ id: 777 }},
                  message: {{ chat: {{ id: 777 }}, message_id: 77 }},
                  data: 'stats:f:lkm',
                }},
              }}),
            }}), env);

            console.log(JSON.stringify({{ checkView, statsAll, statsAospa, statsEmpty, callbacks, calls }}));
            """
        )

        self.assertIn("kb-check.sh", out["checkView"]["text"])
        self.assertIn("/dev/ntsync", out["checkView"]["text"])

        all_txt = out["statsAll"]["text"]
        self.assertIn("5 completed | 3 ok, 1 fail, 1 cancel | Rate: 75%", all_txt)
        self.assertIn("Build Kernel AOSPA", all_txt)
        self.assertIn("Build AOSPA LKM", all_txt)
        self.assertNotIn("Validate Builder", all_txt)
        self.assertIn("Image 41.0 MiB (+1.00 MiB)", all_txt)
        self.assertIn("ccache 35.0% [COLD]", all_txt)

        aospa_txt = out["statsAospa"]["text"]
        self.assertIn("Build Kernel AOSPA", aospa_txt)
        self.assertNotIn("Build AOSPA LKM", aospa_txt)
        self.assertIn("No completed build runs", out["statsEmpty"]["text"])

        self.assertIn("stats:f:", out["callbacks"])
        for cb in out["callbacks"]:
            self.assertLessEqual(len(cb.encode("utf-8")), 64, cb)

        send_calls = [c for c in out["calls"] if "/sendMessage" in c["url"]]
        edit_calls = [c for c in out["calls"] if "/editMessageText" in c["url"]]
        self.assertEqual(len(send_calls), 2)
        self.assertIn("On-Device Kernel Health Check", send_calls[0]["body"]["text"])
        self.assertIn("Build Stats — aospa", send_calls[1]["body"]["text"])
        self.assertEqual(len(edit_calls), 1)
        self.assertIn("Build Stats — lkm", edit_calls[0]["body"]["text"])

    def test_compat_promote_testsusfs_and_matrix_commands(self) -> None:
        worker_url = WORKER.resolve().as_uri()
        out = self.run_node(
            f"""
            import worker, {{
              parseCompatUname,
              parsePromoteCommand,
              renderCompatMessage,
              renderCheckCommandMessage,
            }} from {json.dumps(worker_url)};

            const cAospa = parseCompatUname('Linux localhost 5.10.272-calcite-4512be1ce8-ma71cee43-d3c821dc3 #1 SMP');
            const cBad = parseCompatUname('not-a-kernel');
            const pOk = parsePromoteCommand('marble-aospa-r40 dry');
            const pSeed = parsePromoteCommand('melt-seed');
            const chk = renderCheckCommandMessage();

            const rels = [
              {{
                tag_name: 'marble-aospa-r36',
                name: 'AOSPA r36',
                draft: false,
                body: '| Kernel `uname` | `5.10.272-calcite-aaaaaaaaaa-m11111111-d22222222` |',
              }},
              {{
                tag_name: 'marble-evox-r5',
                name: 'Evolution X r5',
                draft: false,
                body: '| Kernel `uname` | `6.6.90-android15-8-g1234567890ab` |',
              }},
            ];

            const calls = [];
            globalThis.fetch = async (url, init) => {{
              const u = String(url);
              calls.push({{ url: u, method: (init && init.method) || 'GET', body: init && init.body ? JSON.parse(init.body) : null }});
              if (u.includes('/releases?per_page=30')) return new Response(JSON.stringify(rels), {{ status: 200 }});
              if (u.includes('/dispatches')) return new Response(null, {{ status: 204 }});
              return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
            }};

            const env = {{
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
            }};

            const compatView = await renderCompatMessage(env, '5.10.272-calcite-4512be1ce8-ma71cee43-d3c821dc3');

            // Dispatch /testsusfs, /matrix, /promote, and compat:lkm callback
            for (const cmdText of [
              '/testsusfs aospa ksu susfs=latest',
              '/matrix stable',
              '/promote marble-aospa-r40 dry',
            ]) {{
              await worker.fetch(new Request('https://w.example/', {{
                method: 'POST',
                headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
                body: JSON.stringify({{ message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: cmdText }} }}),
              }}), env);
            }}

            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{
                callback_query: {{
                  id: 'cb_lkm',
                  from: {{ id: 777 }},
                  message: {{ chat: {{ id: 777 }}, message_id: 88 }},
                  data: 'compat:lkm:calcite:4512be1ce8',
                }},
              }}),
            }}), env);

            const pForce = parsePromoteCommand('marble-aospa-r42 force');
            const docMsg = {{
              chat: {{ id: 777 }},
              message_id: 99,
              reply_markup: {{
                inline_keyboard: [
                  [{{ text: 'Promote to Public', callback_data: 'promote:ask:marble-aospa-r42' }}],
                  [{{ text: 'Run Logs', url: 'https://github.com/tekocheng/kernel-builder/actions/runs/42' }}],
                ],
              }},
            }};
            for (const [cid, cdata] of [
              ['cb_ask', 'promote:ask:marble-aospa-r42'],
              ['cb_no', 'promote:no:marble-aospa-r42'],
              ['cb_go', 'promote:go:marble-aospa-r42'],
            ]) {{
              await worker.fetch(new Request('https://w.example/', {{
                method: 'POST',
                headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
                body: JSON.stringify({{
                  callback_query: {{ id: cid, from: {{ id: 777 }}, message: docMsg, data: cdata }},
                }}),
              }}), env);
            }}

            console.log(JSON.stringify({{ cAospa, cBad, pOk, pSeed, pForce, chk, compatView, calls }}));
            """
        )

        self.assertEqual(out["cAospa"]["majorMinor"], "5.10")
        self.assertEqual(out["cAospa"]["aospaBranch"], "calcite")
        self.assertEqual(out["cAospa"]["aospaSha"], "4512be1ce8")
        self.assertIn("error", out["cBad"])
        self.assertEqual(out["pOk"]["workflow"], "promote-release.yml")
        self.assertEqual(out["pOk"]["inputs"]["dry_run"], "true")
        self.assertEqual(out["pForce"]["inputs"]["force"], "true")
        self.assertIn("error", out["pSeed"])
        self.assertIn("--doctor", out["chk"]["text"])

        self.assertIn("marble-aospa-r36", out["compatView"]["text"])
        self.assertNotIn("marble-evox-r5", out["compatView"]["text"])
        lkm_btn = out["compatView"]["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(lkm_btn["callback_data"], "compat:lkm:calcite:4512be1ce8")

        dispatches = [c for c in out["calls"] if "/dispatches" in c["url"]]
        urls = [c["url"] for c in dispatches]
        self.assertTrue(any("test-susfs.yml" in u for u in urls), urls)
        self.assertTrue(any("compat-matrix.yml" in u for u in urls), urls)
        self.assertTrue(any("promote-release.yml" in u for u in urls), urls)
        self.assertTrue(any("build-aospa-lkm.yml" in u for u in urls), urls)

        lkm_disp = next(c for c in dispatches if "build-aospa-lkm.yml" in c["url"])
        self.assertEqual(lkm_disp["body"]["inputs"]["include_nomount"], "true")

        # M68: Verify workflow_dispatch input & choice parity for promote-release, test-susfs, compat-matrix, promote-kernelab.
        wf_texts: dict[str, str] = {
            "promote-kernelab.yml": (ROOT / ".github" / "workflows" / "promote-kernelab.yml").read_text(encoding="utf-8"),
        }
        if BUILDER_ROOT is not None:
            for wf_name in ("promote-release.yml", "test-susfs.yml", "compat-matrix.yml", "build-aospa-lkm.yml"):
                wf_texts[wf_name] = (BUILDER_ROOT / ".github" / "workflows" / wf_name).read_text(encoding="utf-8")

        declared_by_wf = {
            name: set(validate_mod.section_inputs(txt, "workflow_dispatch", name))
            for name, txt in wf_texts.items()
        }
        for disp in dispatches:
            matched_wf = next((name for name in declared_by_wf if f"/workflows/{name}/dispatches" in disp["url"]), None)
            if matched_wf is not None:
                sent_inputs = disp["body"].get("inputs") or {}
                unknown = sorted(set(sent_inputs.keys()) - declared_by_wf[matched_wf])
                self.assertEqual(unknown, [], f"{matched_wf} received undeclared inputs: {unknown}")
                for k, v in sent_inputs.items():
                    self.assertIsInstance(v, str, f"{matched_wf} input {k!r} must be str")
                    choices = validate_mod.workflow_choice_options(wf_texts[matched_wf], k)
                    if choices:
                        self.assertIn(v, choices, f"{matched_wf} {k}={v!r} not in {choices}")

        pk_out = self.run_node(
            f"""
            import {{ parsePromoteAppCommand }} from {json.dumps(worker_url)};
            console.log(JSON.stringify({{
              defCmd: parsePromoteAppCommand(''),
              dryCmd: parsePromoteAppCommand('v1.0.1 dry Smoke tested'),
            }}));
            """
        )
        pk_declared = declared_by_wf["promote-kernelab.yml"]
        for key in ("defCmd", "dryCmd"):
            self.assertEqual(pk_out[key]["workflow"], "promote-kernelab.yml")
            sent_inputs = pk_out[key]["inputs"]
            self.assertEqual(sorted(set(sent_inputs.keys()) - pk_declared), [])
            for v in sent_inputs.values():
                self.assertIsInstance(v, str)

        markup_edits = [c for c in out["calls"] if "/editMessageReplyMarkup" in c["url"]]
        self.assertEqual(len(markup_edits), 3, markup_edits)
        ask_kb = markup_edits[0]["body"]["reply_markup"]["inline_keyboard"]
        self.assertEqual(ask_kb[0][0]["callback_data"], "promote:go:marble-aospa-r42")
        self.assertEqual(ask_kb[1][0]["text"], "Run Logs")
        go_kb = markup_edits[2]["body"]["reply_markup"]["inline_keyboard"]
        self.assertEqual(len(go_kb), 1)
        self.assertEqual(go_kb[0][0]["text"], "Run Logs")

    def test_channel_state_escaped_dashes_and_tgapi_caption_fallback(self) -> None:
        worker_url = WORKER.resolve().as_uri()
        out = self.run_node(
            f"""
            import {{
              parseChannelStateFromReleases,
              tgApi,
            }} from {json.dumps(worker_url)};

            const escapedState = JSON.stringify({{
              v: 1,
              updated_at: '2026-12-15T00:00:00Z',
              targets: {{
                '-100111': {{
                  chat_id: '-100111',
                  slots: {{
                    'marble:aospa:ksu': {{
                      tag: 'marble-aospa-r50',
                      title: 'AOSPA -- hotfix --> test',
                      message_id: 42,
                    }},
                  }},
                }},
              }},
              posts_by_tag: {{}},
            }}).replace(/--/g, '\\\\u002d\\\\u002d');

            const parsed = parseChannelStateFromReleases([{{
              tag_name: 'telegram-channel-state',
              body: `<!-- telegram-channel-state:${{escapedState}} -->`,
            }}]);

            const tgCalls = [];
            let first = true;
            globalThis.fetch = async (url, init) => {{
              const body = JSON.parse(init.body);
              tgCalls.push({{ url: String(url), body }});
              if (first) {{
                first = false;
                return new Response(
                  JSON.stringify({{ ok: false, error_code: 400, description: "Bad Request: can't parse entities" }}),
                  {{ status: 400 }},
                );
              }}
              return new Response(JSON.stringify({{ ok: true, result: {{ message_id: 2 }} }}), {{ status: 200 }});
            }};

            const res = await tgApi(
              {{ TELEGRAM_BOT_TOKEN: '123:TOK' }},
              'editMessageCaption',
              {{ chat_id: -100111, message_id: 2, parse_mode: 'HTML', caption: '<b>Hi</b> &amp; &lt;tag&gt;' }},
            );

            console.log(JSON.stringify({{ parsed, tgCalls, res }}));
            """
        )

        slot = out["parsed"]["targets"]["-100111"]["slots"]["marble:aospa:ksu"]
        self.assertEqual(slot["title"], "AOSPA -- hotfix --> test")
        self.assertEqual(len(out["tgCalls"]), 2)
        retry_body = out["tgCalls"][1]["body"]
        self.assertNotIn("parse_mode", retry_body)
        self.assertEqual(retry_body["caption"], "Hi & <tag>")
        self.assertTrue(out["res"]["ok"])

    def test_android12_kmi_compat_and_fix_and_lkm_go_callbacks(self) -> None:
        worker_url = WORKER.resolve().as_uri()
        out = self.run_node(
            f"""
            import worker, {{ parseCompatUname }} from {json.dumps(worker_url)};

            const compatNew = parseCompatUname('5.10.272-android12-calcite-ad050a7306-ma71cee43-d3c821dc3');

            const calls = [];
            globalThis.fetch = async (url, init) => {{
              const u = String(url);
              const method = (init && init.method) || 'GET';
              const body = init && init.body ? JSON.parse(init.body) : null;
              calls.push({{ url: u, method, body }});
              if (u.includes('/dispatches') || u.includes('/rerun-failed-jobs')) {{
                return new Response(null, {{ status: 204 }});
              }}
              return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
            }};

            const env = {{
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
            }};

            const failMsg = {{
              chat: {{ id: 777 }},
              message_id: 201,
              reply_markup: {{
                inline_keyboard: [
                  [{{ text: 'Retry ThinLTO', callback_data: 'fix:thin:888999' }}],
                  [{{ text: 'Run Logs', url: 'https://github.com/tekocheng/kernel-builder/actions/runs/888999' }}],
                ],
              }},
            }};

            for (const [cid, msg, cdata] of [
              ['cb_thin', failMsg, 'fix:thin:888999'],
              ['cb_same', failMsg, 'fix:same:888999'],
              ['cb_lkm_go', {{ chat: {{ id: 777 }}, message_id: 202, reply_markup: {{ inline_keyboard: [[{{ text: 'Build', callback_data: 'lkm:go:calcite:ad050a7306-ma71cee43-d3c821dc3' }}]] }} }}, 'lkm:go:calcite:ad050a7306-ma71cee43-d3c821dc3'],
              ['cb_bad_fix', failMsg, 'fix:badcode:888999'],
              ['cb_bad_lkm', failMsg, 'lkm:go:calcite:not-a-triple'],
            ]) {{
              await worker.fetch(new Request('https://w.example/', {{
                method: 'POST',
                headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
                body: JSON.stringify({{ callback_query: {{ id: cid, from: {{ id: 777 }}, message: msg, data: cdata }} }}),
              }}), env);
            }}

            console.log(JSON.stringify({{ compatNew, calls }}));
            """
        )

        self.assertEqual(out["compatNew"]["kmiTag"], "android12")
        self.assertEqual(out["compatNew"]["aospaBranch"], "calcite")
        self.assertEqual(out["compatNew"]["aospaSha"], "ad050a7306")

        dispatches = [c for c in out["calls"] if "/dispatches" in c["url"]]
        self.assertEqual(len(dispatches), 2)
        self.assertIn("reproduce.yml", dispatches[0]["url"])
        self.assertEqual(dispatches[0]["body"]["inputs"]["run_id"], "888999")
        self.assertEqual(dispatches[0]["body"]["inputs"]["override_lto"], "thin")

        self.assertIn("build-aospa-lkm.yml", dispatches[1]["url"])
        self.assertEqual(dispatches[1]["body"]["inputs"]["source_branch"], "calcite")
        self.assertEqual(dispatches[1]["body"]["inputs"]["ksu_variant"], "All")
        self.assertEqual(dispatches[1]["body"]["inputs"]["kernel_ref"], "ad050a7306-ma71cee43-d3c821dc3")

        reruns = [c for c in out["calls"] if "/actions/runs/888999/rerun-failed-jobs" in c["url"]]
        self.assertEqual(len(reruns), 1)

        alerts = [c for c in out["calls"] if "/answerCallbackQuery" in c["url"] and c["body"].get("show_alert")]
        self.assertEqual(len(alerts), 2)

    def test_yank_command_token_expiry_health_and_lkm_latest(self) -> None:
        out = self.run_node(
            """
            import worker, {
              parseTokenExpiryHeader,
              summarizeHealth,
              parseYankCommand,
              renderYankConfirm,
              extractYankFromPreviewMessage,
            } from './bot/worker.js';

            const nowMs = Date.parse('2026-12-16T02:17:00Z');
            const expWarn = parseTokenExpiryHeader('2026-12-26 02:17:00 UTC', nowMs);
            const expOk = parseTokenExpiryHeader('2027-06-01 00:00:00 UTC', nowMs);
            const expPast = parseTokenExpiryHeader('2026-12-10 00:00:00 UTC', nowMs);
            const expEmpty = parseTokenExpiryHeader('', nowMs);

            const healthText = summarizeHealth(
              [{ name: 'State Backup & Restore', status: 'completed', conclusion: 'success' }],
              { resources: { core: { remaining: 4900, limit: 5000, reset: 1797400000 } } },
              'tekocheng/kernel-builder',
              expWarn
            );

            const protectedYank = parseYankCommand('telegram-news-state reason=bad');
            const parsedYank = parseYankCommand('marble-aospa-multi-r41 Critical regression --announce dry');
            const confirmView = renderYankConfirm(parsedYank);
            const confirmCb = confirmView.reply_markup.inline_keyboard.flat().find((b) => b.callback_data && b.callback_data.startsWith('yank:go:')).callback_data;
            const extracted = extractYankFromPreviewMessage({ text: confirmView.text });
            const strippedTgText = 'Confirm Release Yank\\nTag: marble-aospa-multi-r41\\nMode: live (revert draft & prune index)\\nChannel notice: yes\\n\\nCritical regression';
            const preOffset = strippedTgText.indexOf('Critical regression');
            const extractedPlain = extractYankFromPreviewMessage({
              text: strippedTgText,
              entities: [{ type: 'pre', offset: preOffset, length: 'Critical regression'.length }],
            });

            const calls = [];
            const previewMsgText = confirmView.text;
            globalThis.fetch = async (url, init) => {
              const body = init && init.body ? JSON.parse(init.body) : null;
              calls.push({ url: String(url), method: (init && init.method) || 'GET', body });
              if (String(url).includes('/dispatches')) {
                return new Response(null, { status: 204 });
              }
              return new Response(JSON.stringify({ ok: true, result: { message_id: 91 } }), { status: 200 });
            };

            const env = {
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec_abc',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
              GH_REPO: 'tekocheng/kernel-builder',
            };
            const hdr = { 'X-Telegram-Bot-Api-Secret-Token': 'sec_abc' };

            await worker.fetch(new Request('https://w.example/', {
              method: 'POST',
              headers: hdr,
              body: JSON.stringify({
                message: { from: { id: 777 }, chat: { id: 777 }, text: '/yank marble-aospa-multi-r41 Critical regression --announce' }
              }),
            }), env);

            await worker.fetch(new Request('https://w.example/', {
              method: 'POST',
              headers: hdr,
              body: JSON.stringify({
                callback_query: {
                  id: 'cb_yank_go',
                  from: { id: 777 },
                  data: 'yank:go:1:0',
                  message: {
                    message_id: 91,
                    chat: { id: 777 },
                    text: strippedTgText,
                    entities: [{ type: 'pre', offset: preOffset, length: 'Critical regression'.length }],
                  }
                }
              }),
            }), env);

            await worker.fetch(new Request('https://w.example/', {
              method: 'POST',
              headers: hdr,
              body: JSON.stringify({
                callback_query: {
                  id: 'cb_yank_cancel',
                  from: { id: 777 },
                  data: 'yank:cancel',
                  message: { message_id: 91, chat: { id: 777 }, text: previewMsgText }
                }
              }),
            }), env);

            await worker.fetch(new Request('https://w.example/', {
              method: 'POST',
              headers: hdr,
              body: JSON.stringify({
                callback_query: {
                  id: 'cb_lkm_latest',
                  from: { id: 777 },
                  data: 'lkm:go:calcite:latest',
                  message: { message_id: 92, chat: { id: 777 }, text: 'alert' }
                }
              }),
            }), env);

            console.log(JSON.stringify({
              expWarn,
              expOkStatus: expOk && expOk.status,
              expPastStatus: expPast && expPast.status,
              expEmpty,
              healthText,
              protectedYank,
              parsedYank,
              confirmCb,
              extracted,
              extractedPlain,
              calls,
            }));
            """
        )

        self.assertEqual(out["expWarn"]["status"], "expiring")
        self.assertEqual(out["expWarn"]["daysLeft"], 10)
        self.assertEqual(out["expOkStatus"], "ok")
        self.assertEqual(out["expPastStatus"], "expired")
        self.assertIsNone(out["expEmpty"])
        self.assertIn("GH_TOKEN Expiry", out["healthText"]["text"])
        self.assertIn("error", out["protectedYank"])
        self.assertEqual(out["parsedYank"]["tag"], "marble-aospa-multi-r41")
        self.assertTrue(out["parsedYank"]["announce"])
        self.assertTrue(out["parsedYank"]["dry"])
        self.assertEqual(out["extracted"]["tag"], "marble-aospa-multi-r41")
        self.assertEqual(out["extracted"]["reason"], "Critical regression")
        self.assertEqual(out["extractedPlain"]["tag"], "marble-aospa-multi-r41")
        self.assertEqual(out["extractedPlain"]["reason"], "Critical regression")
        self.assertLessEqual(len(out["confirmCb"].encode("utf-8")), 64)

        dispatches = [c for c in out["calls"] if "/dispatches" in c["url"]]
        yank_dispatch = next(c for c in dispatches if "/workflows/channel-manager.yml/dispatches" in c["url"])
        self.assertEqual(yank_dispatch["body"]["inputs"]["action"], "yank-release")
        self.assertEqual(yank_dispatch["body"]["inputs"]["tag"], "marble-aospa-multi-r41")
        self.assertEqual(yank_dispatch["body"]["inputs"]["announce_yank"], "true")
        self.assertEqual(yank_dispatch["body"]["inputs"]["dry_run"], "false")
        self.assertEqual(yank_dispatch["body"]["inputs"]["note"], "Critical regression")

        lkm_dispatch = next(c for c in dispatches if "/workflows/build-aospa-lkm.yml/dispatches" in c["url"])
        self.assertEqual(lkm_dispatch["body"]["inputs"]["source_branch"], "calcite")
        self.assertEqual(lkm_dispatch["body"]["inputs"]["kernel_ref"], "")

        cancelled_edits = [c for c in out["calls"] if "/editMessageText" in c["url"] and "cancel" in str(c["body"].get("text", "")).lower()]
        self.assertGreaterEqual(len(cancelled_edits), 1)

    def test_modular_handlers_pure_factories_and_github_links_allowed(self) -> None:
        src_dir = ROOT / "bot" / "src"
        split_files = [
            src_dir / "handlers.js",
            src_dir / "handlers_commands.js",
            src_dir / "handlers_callbacks_ops.js",
            src_dir / "handlers_callbacks_build.js",
        ]
        for path in split_files:
            self.assertTrue(path.is_file(), f"Missing modular handler file: {path}")
            line_count = len(path.read_text(encoding="utf-8").splitlines())
            self.assertLess(line_count, 800, f"{path.name} exceeded 800 lines ({line_count})")

        for js_path in [WORKER, *sorted(src_dir.glob("*.js"))]:
            txt = js_path.read_text(encoding="utf-8")
            for forbidden in ("registerWorkflowRegistries", "registerSourceKeyToRom", "registerChangelogCatalog"):
                self.assertNotIn(forbidden, txt, f"Found stale mutable singleton {forbidden} in {js_path.name}")

        out = self.run_node(
            """
            import fs from 'node:fs';
            import path from 'node:path';
            import { createReleasesDiff } from './bot/src/releases_diff.js';
            import { createOpsHealth } from './bot/src/ops_health.js';
            import { createChangelog } from './bot/src/changelog.js';
            import { createCron } from './bot/src/cron.js';
            import { parseAnnounceCommand, parseEditCaptionCommand } from './bot/src/channel_news.js';

            const allFiles = [
              'bot/worker.js',
              ...fs.readdirSync('bot/src').filter((n) => n.endsWith('.js')).sort().map((n) => `bot/src/${n}`),
            ];
            const graph = new Map();
            for (const f of allFiles) {
              const src = fs.readFileSync(f, 'utf8');
              const deps = [];
              for (const m of src.matchAll(/import\\s+[^;]+?from\\s+['"]([^'"]+)['"]/g)) {
                if (m[1].startsWith('.')) {
                  deps.push(path.posix.normalize(path.posix.join(path.posix.dirname(f), m[1])));
                }
              }
              graph.set(f, deps);
            }
            const visiting = new Set();
            const visited = new Set();
            const cycles = [];
            function dfs(node, stack) {
              if (visiting.has(node)) {
                cycles.push([...stack.slice(stack.indexOf(node)), node]);
                return;
              }
              if (visited.has(node)) return;
              visiting.add(node);
              for (const nxt of graph.get(node) || []) dfs(nxt, [...stack, node]);
              visiting.delete(node);
              visited.add(node);
            }
            for (const f of allFiles) dfs(f, []);

            // Pure factory isolation tests
            const customRd = createReleasesDiff({ sourceKeyToRom: { mycustom: 'CustomROM' } });
            const defaultRd = createReleasesDiff();
            const customRom = customRd.classifyReleaseRom({ body: '<!-- release-audit: {"source":"mycustom"} -->' });
            const defaultRom = defaultRd.classifyReleaseRom({ body: '<!-- release-audit: {"source":"mycustom"} -->' });

            const customOh = createOpsHealth({ healthWorkflowNames: ['OnlyThisWF'] });
            const defaultOh = createOpsHealth();
            const customHealth = customOh.summarizeHealth(
              [{ name: 'OnlyThisWF', status: 'completed', conclusion: 'success' }],
              { resources: { core: { remaining: 5000, limit: 5000, reset: 1797400000 } } },
              'o/r',
            ).text;
            const defaultHealth = defaultOh.summarizeHealth(
              [{ name: 'OnlyThisWF', status: 'completed', conclusion: 'success' }],
              { resources: { core: { remaining: 5000, limit: 5000, reset: 1797400000 } } },
              'o/r',
            ).text;

            const customCl = createChangelog({ lkmBranches: ['obsidian'] });
            const defaultCl = createChangelog();
            const customTarget = customCl.parseChangelogTarget('lkm obsidian');
            const defaultTarget = defaultCl.parseChangelogTarget('lkm obsidian');

            const cron = createCron();
            const cronSkip = await cron.handleScheduledCron({}, { GH_TOKEN: '', GH_REPO: 'o/r' });

            const annGh = parseAnnounceCommand('channel https://github.com/tekocheng/kernel-builder https://tekocheng.github.io/kernel-builder/ \\u{1F680}');
            const annEmojiOnly = parseAnnounceCommand('channel \\u{1F680}');
            const editGh = parseEditCaptionCommand('marble-aospa-r40 Checked https://github.com/tekocheng/kernel-builder/releases/tag/r40 \\u{1F525}');

            console.log(JSON.stringify({
              cycles,
              customRom,
              defaultRom,
              customHealth,
              defaultHealth,
              customTarget,
              defaultTarget,
              cronSkip,
              annGh,
              annEmojiOnly,
              editGh,
            }));
            """
        )

        self.assertEqual(out["cycles"], [])
        self.assertEqual(out["customRom"], "CustomROM")
        self.assertEqual(out["defaultRom"], "Other")
        self.assertIn("OnlyThisWF", out["customHealth"])
        self.assertNotIn("Smart Auto-Build", out["customHealth"])
        self.assertIn("Smart Auto-Build", out["defaultHealth"])
        self.assertEqual(out["customTarget"]["lkmBranch"], "obsidian")
        self.assertIn("error", out["defaultTarget"])
        self.assertEqual(out["cronSkip"]["reason"], "missing GH_TOKEN")
        self.assertEqual(
            out["annGh"],
            {
                "target": "channel",
                "silent": False,
                "text": "https://github.com/tekocheng/kernel-builder https://tekocheng.github.io/kernel-builder/",
            },
        )
        self.assertIn("error", out["annEmojiOnly"])
        self.assertEqual(
            out["editGh"]["inputs"]["note"],
            "Checked https://github.com/tekocheng/kernel-builder/releases/tag/r40",
        )

    def test_dual_repo_routing_builder_vs_telegram_artifact(self) -> None:
        out = self.run_node(
            f"""
            import worker, {{
              repoFromEnv,
              telegramRepoFromEnv,
              workflowTargetRepo,
              handleScheduledCron,
            }} from {json.dumps(WORKER.as_uri())};

            const calls = [];
            globalThis.fetch = async (url, init) => {{
              const u = String(url);
              calls.push({{ url: u, method: (init && init.method) || 'GET', body: init && init.body ? JSON.parse(init.body) : null }});
              if (u.includes('/dispatches')) return new Response(null, {{ status: 204 }});
              if (u.includes('/releases?per_page=100')) {{
                return new Response(JSON.stringify([
                  {{ tag_name: 'telegram-news-state', draft: true, body: '<!-- telegram-news-state:{{"v":1,"feeds":{{}}}} -->' }},
                ]), {{ status: 200 }});
              }}
              if (u.includes('/contents/config/news-feeds.json')) {{
                const cfg = Buffer.from(JSON.stringify({{ feeds: [{{ id: 'kernelsu', type: 'github_release', enabled: true }}] }})).toString('base64');
                return new Response(JSON.stringify({{ content: cfg }}), {{ status: 200 }});
              }}
              if (u.includes('/repos/tekocheng/telegram-artifact/actions/runs?')) {{
                return new Response(JSON.stringify({{
                  workflow_runs: [{{ id: 201, name: 'Telegram News Feed', run_number: 9, status: 'completed', conclusion: 'success', updated_at: '2026-12-16T10:00:00Z' }}],
                }}), {{ status: 200 }});
              }}
              if (u.includes('/repos/tekocheng/kernel-builder/actions/runs?')) {{
                return new Response(JSON.stringify({{
                  workflow_runs: [{{ id: 101, name: 'Smart Auto-Build', run_number: 5, status: 'completed', conclusion: 'success', updated_at: '2026-12-16T09:00:00Z' }}],
                }}), {{ status: 200 }});
              }}
              if (u.includes('/actions/workflows/news-feed.yml/runs?')) {{
                return new Response(JSON.stringify({{ workflow_runs: [] }}), {{ status: 200 }});
              }}
              if (u.includes('/rate_limit')) {{
                return new Response(JSON.stringify({{ resources: {{ core: {{ remaining: 4990, limit: 5000, reset: 1796990400 }} }} }}), {{ status: 200 }});
              }}
              return new Response(JSON.stringify({{ ok: true, result: {{}} }}), {{ status: 200 }});
            }};

            const defaultEnv = {{
              TELEGRAM_BOT_TOKEN: '123:TOK',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
            }};

            const defaults = {{
              gh: repoFromEnv(defaultEnv),
              tg: telegramRepoFromEnv(defaultEnv),
              newsTarget: workflowTargetRepo(defaultEnv, 'news-feed.yml'),
              buildTarget: workflowTargetRepo(defaultEnv, 'build-aosp.yml'),
              overrideTg: workflowTargetRepo({{ ...defaultEnv, TELEGRAM_REPO: 'https://github.com/acme/tg-art.git' }}, 'news-feed.yml'),
            }};

            // /news view reads telegram-artifact
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/news' }} }}),
            }}), defaultEnv);

            // /news check dispatches news-feed.yml on telegram-artifact
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/news check' }} }}),
            }}), defaultEnv);

            // /health merges runs from BOTH kernel-builder and telegram-artifact
            await worker.fetch(new Request('https://w.example/', {{
              method: 'POST',
              headers: {{ 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ from: {{ id: 777 }}, chat: {{ id: 777 }}, text: '/health' }} }}),
            }}), defaultEnv);

            // Scheduled cron checks & dispatches news-feed.yml on telegram-artifact
            const cronRes = await handleScheduledCron({{ cron: '17 */2 * * *' }}, defaultEnv, Date.parse('2026-12-16T12:00:00Z'));

            console.log(JSON.stringify({{ defaults, cronRes, calls }}));
            """
        )

        self.assertEqual(out["defaults"]["gh"], "tekocheng/kernel-builder")
        self.assertEqual(out["defaults"]["tg"], "tekocheng/telegram-artifact")
        self.assertEqual(out["defaults"]["newsTarget"], "tekocheng/telegram-artifact")
        self.assertEqual(out["defaults"]["buildTarget"], "tekocheng/kernel-builder")
        self.assertEqual(out["defaults"]["overrideTg"], "acme/tg-art")
        self.assertTrue(out["cronRes"]["ok"])
        self.assertIn("tekocheng/telegram-artifact", out["cronRes"]["actionsUrl"])

        urls = [c["url"] for c in out["calls"]]
        self.assertTrue(any("/repos/tekocheng/telegram-artifact/contents/config/news-feeds.json" in u for u in urls))
        self.assertTrue(any("/repos/tekocheng/telegram-artifact/actions/workflows/news-feed.yml/dispatches" in u for u in urls))
        self.assertTrue(any("/repos/tekocheng/telegram-artifact/actions/runs?per_page=15" in u for u in urls))
        self.assertTrue(any("/repos/tekocheng/kernel-builder/actions/runs?per_page=50" in u for u in urls))
        health_msg = next(c["body"]["text"] for c in out["calls"] if "/sendMessage" in c["url"] and "System Health" in c["body"]["text"])
        self.assertIn("Smart Auto-Build", health_msg)
        self.assertIn("Telegram News Feed", health_msg)

    def test_lto_auto_defaults_and_commands(self) -> None:
        out = self.run_node(
            """
            import {
              parseQuickCommand,
              parseDryRunCommand,
              parseRebuildCommand,
              decodeState,
              buildWorkflowPayload,
              OPS_ACTIONS,
            } from './bot/worker.js';

            const biancaQuick = parseQuickCommand('aosp', 'bianca ksu');
            const explicitAuto = parseQuickCommand('aosp', 'bianca ksu lto=auto');
            const drDefault = parseDryRunCommand('bianca ksu');
            const drAuto = parseDryRunCommand('bianca ksu lto=auto');
            const rbAuto = parseRebuildCommand('marble-r1 lto=auto');
            const decAuto = decodeState('a:2:1:ln0am10:0:go');
            const payloadAuto = buildWorkflowPayload(decAuto.state);
            const autoBuildOp = OPS_ACTIONS.find((a) => a.id === 'auto-build');
            console.log(JSON.stringify({
              biancaLto: biancaQuick.inputs.lto,
              explicitAutoLto: explicitAuto.inputs.lto,
              drDefaultLto: drDefault.inputs.lto,
              drAutoLto: drAuto.inputs.lto,
              rbAutoLto: rbAuto.inputs.override_lto,
              payloadAutoLto: payloadAuto.inputs.lto,
              opAutoLto: autoBuildOp.inputs.lto,
            }));
            """
        )
        self.assertEqual(out["biancaLto"], "auto")
        self.assertEqual(out["explicitAutoLto"], "auto")
        self.assertEqual(out["drDefaultLto"], "auto")
        self.assertEqual(out["drAutoLto"], "auto")
        self.assertEqual(out["rbAutoLto"], "auto")
        self.assertEqual(out["payloadAutoLto"], "auto")
        self.assertEqual(out["opAutoLto"], "auto")


if __name__ == "__main__":
    unittest.main()
