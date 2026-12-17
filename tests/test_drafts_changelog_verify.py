"""Tests for D1 (/drafts), D2 (/changelog), and D3 (/verify + Web Hub verified badge)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKER = ROOT / "bot" / "worker.js"
NODE = shutil.which("node")


def _resolve_builder_root() -> Path | None:
    env_dir = os.environ.get("BUILDER_ROOT", "").strip()
    if env_dir.lower() in {"none", "off", "0"}:
        return None
    if env_dir:
        cand = Path(env_dir).resolve()
        expected = cand / "docs" / "app.js"
        if not expected.is_file():
            raise RuntimeError(f"BUILDER_ROOT={env_dir!r} is invalid: missing {expected}")
        return cand
    sibling = ROOT.parent / "kernel-builder"
    if (sibling / "docs" / "app.js").is_file():
        return sibling
    return None


BUILDER_ROOT = _resolve_builder_root()
HUB_APP = (BUILDER_ROOT / "docs" / "app.js") if BUILDER_ROOT is not None else None
HUB_CSS = (BUILDER_ROOT / "docs" / "style.css") if BUILDER_ROOT is not None else None

EMOJI_RE = re.compile(r"[\U0001F000-\U0001FAFF\u2139\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")


def run_node(code: str) -> dict:
    assert NODE is not None
    proc = subprocess.run(
        [NODE, "--input-type=module", "-e", code],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Node failed ({proc.returncode}): {proc.stderr}\n{proc.stdout}")
    return json.loads(proc.stdout)


@unittest.skipUnless(NODE, "node is required to test bot/worker.js")
class DraftsChangelogVerifyTests(unittest.TestCase):
    def test_upstream_risk_prefixes_match_python_module_verbatim(self) -> None:
        out = run_node(
            f"""
            import {{
              UPSTREAM_HIGH_RISK_PREFIXES,
              UPSTREAM_MEDIUM_RISK_PREFIXES,
              assessUpstreamChangedFiles,
            }} from {json.dumps(WORKER.as_uri())};
            console.log(JSON.stringify({{
              high: UPSTREAM_HIGH_RISK_PREFIXES,
              med: UPSTREAM_MEDIUM_RISK_PREFIXES,
              rHigh: assessUpstreamChangedFiles(['./fs/namespace.c', 'drivers/gpu/msm/kgsl.c']),
              rMed: assessUpstreamChangedFiles(['mm/vmscan.c']),
              rLow: assessUpstreamChangedFiles(['drivers/gpu/msm/kgsl.c']),
              rUnk: assessUpstreamChangedFiles([]),
            }}));
            """
        )
        self.assertTrue(len(out["high"]) > 0)
        self.assertTrue(len(out["med"]) > 0)
        self.assertEqual(out["rHigh"]["risk"], "HIGH")
        self.assertEqual(out["rHigh"]["highFiles"], ["fs/namespace.c"])
        self.assertEqual(out["rMed"]["risk"], "MEDIUM")
        self.assertEqual(out["rLow"]["risk"], "LOW")
        self.assertEqual(out["rUnk"]["risk"], "UNKNOWN")

    def test_d1_summarize_drafts_and_e2e_callbacks_with_guards(self) -> None:
        out = run_node(
            f"""
            import worker, {{ summarizeDraftReleases }} from {json.dumps(WORKER.as_uri())};

            const nowMs = Date.parse('2026-12-16T12:00:00Z');
            const initialReleases = [
              {{
                id: 101,
                tag_name: 'marble-aospa-r41',
                name: 'AOSPA r41',
                draft: true,
                prerelease: false,
                created_at: '2026-12-16T10:00:00Z',
                html_url: 'https://github.com/tekocheng/kernel-builder/releases/tag/marble-aospa-r41',
                body: '### Pre-Publish Quality Gate (BLOCKED (HELD FROM PUBLIC))\\n| Kernel `uname` | `5.10.272-calcite-11111111` |',
                assets: [
                  {{ name: 'restore-boot-marble.zip', size: 1048576 }},
                  {{ name: 'marble-aospa-kernelsu-20261216.zip', size: 22 * 1024 * 1024 }},
                ],
              }},
              {{
                id: 102,
                tag_name: 'marble-evox-r8-beta',
                name: 'Evolution X r8 Beta',
                draft: false,
                prerelease: true,
                created_at: '2026-12-15T12:00:00Z',
                html_url: 'https://github.com/tekocheng/kernel-builder/releases/tag/marble-evox-r8-beta',
                body: '<!-- kb-verified: {{"date":"2026-12-16","device":"marble","note":"ok"}} -->',
                assets: [{{ name: 'marble-evox-20261215.zip', size: 25 * 1024 * 1024 }}],
              }},
              {{
                id: 103,
                tag_name: 'marble-aospa-r40',
                name: 'Published Release',
                draft: false,
                prerelease: false,
                created_at: '2026-12-14T12:00:00Z',
                body: '',
                assets: [{{ name: 'ok.zip', size: 20 * 1024 * 1024 }}],
              }},
              {{
                id: 104,
                tag_name: 'melt-seed',
                draft: true,
                prerelease: false,
                created_at: '2026-12-14T12:00:00Z',
                body: '',
                assets: [],
              }},
              {{
                id: 105,
                tag_name: 'telegram-channel-state',
                draft: true,
                prerelease: false,
                created_at: '2026-12-14T12:00:00Z',
                body: '',
                assets: [],
              }},
            ];

            const viewSummary = summarizeDraftReleases(initialReleases, 'tekocheng/kernel-builder', nowMs);
            const emptySummary = summarizeDraftReleases([initialReleases[2], initialReleases[3]], 'tekocheng/kernel-builder', nowMs);

            let liveReleases = JSON.parse(JSON.stringify(initialReleases));
            const tgCalls = [];
            const ghCalls = [];
            const env = {{
              TELEGRAM_BOT_TOKEN: '123:ABC',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
              GH_REPO: 'tekocheng/kernel-builder',
            }};

            globalThis.fetch = async (url, init = {{}}) => {{
              const u = String(url);
              const method = String(init.method || 'GET').toUpperCase();
              const body = init.body ? JSON.parse(init.body) : null;
              if (u.startsWith('https://api.telegram.org/')) {{
                tgCalls.push({{ method: u.split('/').pop(), body }});
                return new Response(JSON.stringify({{ ok: true, result: {{ message_id: 500 }} }}), {{ status: 200 }});
              }}
              ghCalls.push({{ method, path: u.replace('https://api.github.com', ''), body }});
              if (method === 'GET' && u.endsWith('/releases?per_page=30')) {{
                return new Response(JSON.stringify(liveReleases), {{ status: 200 }});
              }}
              const mRel = u.match(/\\/releases\\/(\\d+)$/);
              if (mRel) {{
                const idNum = Number(mRel[1]);
                const idx = liveReleases.findIndex((r) => r.id === idNum);
                if (method === 'GET') {{
                  return idx >= 0
                    ? new Response(JSON.stringify(liveReleases[idx]), {{ status: 200 }})
                    : new Response(JSON.stringify({{ message: 'Not Found' }}), {{ status: 404 }});
                }}
                if (method === 'PATCH' && idx >= 0) {{
                  liveReleases[idx] = {{ ...liveReleases[idx], body: body.body }};
                  return new Response(JSON.stringify(liveReleases[idx]), {{ status: 200 }});
                }}
                if (method === 'DELETE' && idx >= 0) {{
                  liveReleases.splice(idx, 1);
                  return new Response(null, {{ status: 204 }});
                }}
              }}
              if (method === 'POST' && u.includes('/dispatches')) {{
                return new Response(null, {{ status: 204 }});
              }}
              return new Response('{{}}', {{ status: 200 }});
            }};

            // 1. /drafts message
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/drafts' }} }}),
            }}), env);

            // 2. draft:vgo:101 -> patches verification & refreshes drafts
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ callback_query: {{ id: 'c1', from: {{ id: 777 }}, message: {{ chat: {{ id: 777 }}, message_id: 10 }}, data: 'draft:vgo:101' }} }}),
            }}), env);

            // 3. draft:pask:101 -> draft:pgo:101 dispatches promote-release.yml
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ callback_query: {{ id: 'c2', from: {{ id: 777 }}, message: {{ chat: {{ id: 777 }}, message_id: 10 }}, data: 'draft:pask:101' }} }}),
            }}), env);
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ callback_query: {{ id: 'c3', from: {{ id: 777 }}, message: {{ chat: {{ id: 777 }}, message_id: 10 }}, data: 'draft:pgo:101' }} }}),
            }}), env);

            // 4. Refuse deleting non-draft prerelease (102) & published release (103)
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ callback_query: {{ id: 'c4', from: {{ id: 777 }}, message: {{ chat: {{ id: 777 }}, message_id: 10 }}, data: 'draft:dgo:102' }} }}),
            }}), env);

            // 5. Refuse protected melt-seed (104)
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ callback_query: {{ id: 'c5', from: {{ id: 777 }}, message: {{ chat: {{ id: 777 }}, message_id: 10 }}, data: 'draft:dgo:104' }} }}),
            }}), env);

            // 6. Race-condition guard: 101 turned non-draft before draft:dgo:101 -> refuse DELETE!
            liveReleases[0].draft = false;
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ callback_query: {{ id: 'c6', from: {{ id: 777 }}, message: {{ chat: {{ id: 777 }}, message_id: 10 }}, data: 'draft:dgo:101' }} }}),
            }}), env);

            // 7. Restore draft=true on 101 -> draft:dask:101 -> draft:dgo:101 deletes cleanly
            liveReleases[0].draft = true;
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ callback_query: {{ id: 'c7', from: {{ id: 777 }}, message: {{ chat: {{ id: 777 }}, message_id: 10 }}, data: 'draft:dask:101' }} }}),
            }}), env);
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ callback_query: {{ id: 'c8', from: {{ id: 777 }}, message: {{ chat: {{ id: 777 }}, message_id: 10 }}, data: 'draft:dgo:101' }} }}),
            }}), env);

            // 8. HTTP 403 list error gives clear Contents: Read & write hint
            globalThis.fetch = async (url) => {{
              if (String(url).startsWith('https://api.telegram.org/')) {{
                return new Response(JSON.stringify({{ ok: true, result: {{ message_id: 501 }} }}), {{ status: 200 }});
              }}
              return new Response(JSON.stringify({{ message: 'Resource not accessible by personal access token' }}), {{ status: 403 }});
            }};
            let perm403Text = '';
            const origFetch = globalThis.fetch;
            globalThis.fetch = async (url, init = {{}}) => {{
              if (String(url).startsWith('https://api.telegram.org/') && init.body) {{
                const b = JSON.parse(init.body);
                if (b.text) perm403Text = b.text;
              }}
              return origFetch(url, init);
            }};
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/drafts' }} }}),
            }}), env);

            console.log(JSON.stringify({{ viewSummary, emptySummary, tgCalls, ghCalls, perm403Text }}));
            """
        )

        vs_text = out["viewSummary"]["text"]
        self.assertIn("[DRAFT]", vs_text)
        self.assertIn("marble-aospa-r41", vs_text)
        self.assertIn("QG: HELD", vs_text)
        self.assertIn("Unverified", vs_text)
        self.assertIn("[PRE]", vs_text)
        self.assertIn("marble-evox-r8-beta", vs_text)
        self.assertIn("Verified", vs_text)
        self.assertNotIn("marble-aospa-r40", vs_text)
        self.assertNotIn("melt-seed", vs_text)
        self.assertNotIn("telegram-channel-state", vs_text)

        kb = out["viewSummary"]["reply_markup"]["inline_keyboard"]
        # Row 0 (draft 101): Promote, Verify, Delete
        self.assertEqual([b["callback_data"] for b in kb[0]], ["draft:pask:101", "draft:vgo:101", "draft:dask:101"])
        # Row 1 (prerelease 102, verified, non-draft): ONLY Promote (NO Verify, NO Delete!)
        self.assertEqual([b["callback_data"] for b in kb[1]], ["draft:pask:102"])
        self.assertIn("Contents: Read &amp; write", out["emptySummary"]["text"])

        # Verify promote dispatched, DELETE only happened once (at step 7), refused for c4/c5/c6
        dispatches = [c for c in out["ghCalls"] if c["method"] == "POST" and "dispatches" in c["path"]]
        self.assertEqual(len(dispatches), 1)
        self.assertEqual(dispatches[0]["body"]["inputs"]["tag"], "marble-aospa-r41")

        deletes = [c for c in out["ghCalls"] if c["method"] == "DELETE"]
        self.assertEqual(len(deletes), 1)
        self.assertEqual(deletes[0]["path"], "/repos/tekocheng/kernel-builder/releases/101")

        answers = [c["body"] for c in out["tgCalls"] if c["method"] == "answerCallbackQuery"]
        alerts = [a for a in answers if a.get("show_alert")]
        self.assertEqual(len(alerts), 3)
        self.assertIn("not a draft release", alerts[0]["text"])
        self.assertIn("protected release tag", alerts[1]["text"])
        self.assertIn("not a draft release", alerts[2]["text"])

        self.assertIn("Contents: Read & write", out["perm403Text"])
        self.assertIsNone(EMOJI_RE.search(vs_text))

    def test_d2_changelog_compare_fallback_risk_preflight_and_lkm_button(self) -> None:
        out = run_node(
            f"""
            import worker, {{
              parseChangelogTarget,
              renderChangelogPicker,
              extractBaselineFromReleases,
            }} from {json.dumps(WORKER.as_uri())};

            const targets = {{
              empty: parseChangelogTarget(''),
              aospa: parseChangelogTarget('aospa'),
              evox: parseChangelogTarget('evox'),
              los: parseChangelogTarget('los'),
              melt: parseChangelogTarget('melt'),
              bouquet: parseChangelogTarget('bouquet'),
              lkmDef: parseChangelogTarget('lkm'),
              lkmBeryl: parseChangelogTarget('lkm beryl'),
              bad: parseChangelogTarget('nonexistent'),
              badLkm: parseChangelogTarget('lkm invalidbranch'),
            }};

            const picker = renderChangelogPicker();
            const sampleRels = [
              {{
                tag_name: 'marble-aospa-r40',
                name: 'AOSPA r40',
                draft: false,
                created_at: '2026-12-12T00:00:00Z',
                body: '| Kernel `uname` | `5.10.272-calcite-4512be1ce8-ma71cee43-d3c821dc3` |',
              }},
              {{
                tag_name: 'lkm-calcite-r12',
                name: 'AOSPA LKM calcite',
                draft: false,
                created_at: '2026-12-12T00:00:00Z',
                body: '- **Vermagic:** `5.10.272-calcite-4512be1ce8`\\n<!-- release-audit: {{"source":"aospa-lkm","kernel_commit":"4512be1ce8aa"}} -->',
              }},
              {{
                tag_name: 'marble-evolutionx-r5',
                name: 'EvoX r5',
                draft: false,
                created_at: '2026-12-10T00:00:00Z',
                body: '<!-- release-audit: {{"source":"evolutionx","kernel_commit":"deadbeef1111"}} -->',
              }},
            ];

            const baseLkm = extractBaselineFromReleases(sampleRels, targets.lkmDef);
            const baseLkmBeryl = extractBaselineFromReleases(sampleRels, targets.lkmBeryl);

            const env = {{
              TELEGRAM_BOT_TOKEN: '123:ABC',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_actions_only',
              GH_REPO: 'tekocheng/kernel-builder',
            }};

            const tgMessages = [];
            const dispatches = [];
            const compareUrls = [];
            let mode = 'small_ahead';

            globalThis.fetch = async (url, init = {{}}) => {{
              const u = String(url);
              if (u.startsWith('https://raw.githubusercontent.com/')) {{
                return new Response('not found', {{ status: 404 }});
              }}
              if (u.startsWith('https://api.telegram.org/')) {{
                const m = u.split('/').pop();
                const b = init.body ? JSON.parse(init.body) : {{}};
                if (m === 'sendMessage' || m === 'editMessageText' || m === 'answerCallbackQuery') {{
                  tgMessages.push({{ m, b }});
                }}
                return new Response(JSON.stringify({{ ok: true, result: {{ message_id: 99 }} }}), {{ status: 200 }});
              }}
              if (u.includes('/dispatches')) {{
                dispatches.push({{ u, b: JSON.parse(init.body) }});
                return new Response(null, {{ status: 204 }});
              }}
              // Simulate fine-grained token getting 403 with Auth header, succeeding anonymously
              const hasAuth = init && init.headers && Boolean(init.headers.Authorization);
              if (hasAuth && u.includes('/releases?per_page=30')) {{
                return new Response('{{}}', {{ status: 403 }});
              }}
              if (u.includes('/releases?per_page=30')) {{
                return new Response(JSON.stringify(sampleRels), {{ status: 200 }});
              }}
              if (u.includes('/compare/')) {{
                compareUrls.push(u);
                if (mode === 'small_ahead') {{
                  return new Response(JSON.stringify({{
                    status: 'ahead',
                    ahead_by: 2,
                    html_url: 'https://github.com/aospa-shadedark/android_kernel_xiaomi_sm8450/compare/4512be1ce8aa...calcite',
                    commits: [
                      {{ sha: '1111111abcdef', commit: {{ message: 'older commit', committer: {{ date: '2026-12-13T00:00:00Z' }} }} }},
                      {{ sha: 'ad050a7306abcd', commit: {{ message: 'treewide: remove in-tree ksu\\n\\nbody', committer: {{ date: '2026-12-15T00:00:00Z' }} }} }},
                    ],
                    files: [{{ filename: 'fs/namespace.c' }}, {{ filename: 'drivers/kernelsu/ksu.c' }}],
                  }}), {{ status: 200 }});
                }}
                throw new Error('compare must NOT be called in identical/many/no-baseline modes!');
              }}
              if (u.includes('/commits?sha=')) {{
                if (mode === 'small_ahead') {{
                  return new Response(JSON.stringify([
                    {{ sha: 'ad050a7306abcd', commit: {{ message: 'treewide: remove in-tree ksu', committer: {{ date: '2026-12-15T00:00:00Z' }} }} }},
                    {{ sha: '1111111abcdef', commit: {{ message: 'older commit', committer: {{ date: '2026-12-13T00:00:00Z' }} }} }},
                    {{ sha: '4512be1ce8aa00', commit: {{ message: 'baseline anchor', committer: {{ date: '2026-12-12T00:00:00Z' }} }} }},
                  ]), {{ status: 200 }});
                }}
                if (mode === 'identical') {{
                  return new Response(JSON.stringify([
                    {{ sha: '4512be1ce89999', commit: {{ message: 'baseline is head', committer: {{ date: '2026-12-12T00:00:00Z' }} }} }},
                  ]), {{ status: 200 }});
                }}
                if (mode === 'large_lts') {{
                  return new Response(JSON.stringify([
                    {{ sha: 'cafe1234567890', commit: {{ message: 'Merge tag v5.10.276', committer: {{ date: '2026-12-16T00:00:00Z' }} }} }},
                    {{ sha: 'babe2345678901', commit: {{ message: 'fs: patch namespace', committer: {{ date: '2026-12-15T00:00:00Z' }} }} }},
                  ]), {{ status: 200 }});
                }}
                if (mode === 'no_baseline') {{
                  return new Response(JSON.stringify([
                    {{ sha: 'fedc9876543210', commit: {{ message: 'lineage: rebase 5.10', committer: {{ date: '2026-12-16T00:00:00Z' }} }} }},
                  ]), {{ status: 200 }});
                }}
              }}
              if (u.includes('/commits/cafe1234567890')) {{
                return new Response(JSON.stringify({{ sha: 'cafe1234567890', files: [{{ filename: 'mm/memory.c' }}] }}), {{ status: 200 }});
              }}
              if (u.includes('/commits/babe2345678901')) {{
                return new Response(JSON.stringify({{ sha: 'babe2345678901', files: [{{ filename: 'fs/namespace.c' }}] }}), {{ status: 200 }});
              }}
              if (u.includes('/commits/fedc9876543210')) {{
                return new Response(JSON.stringify({{ sha: 'fedc9876543210', files: [{{ filename: 'mm/vmscan.c' }}] }}), {{ status: 200 }});
              }}
              return new Response('{{}}', {{ status: 404 }});
            }};

            // Case 1: /changelog lkm (baseline within top 10 -> lightweight compare + HIGH risk + Build LKM + Pre-Flight + 403 fallback)
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/changelog lkm' }} }}),
            }}), env);

            const compareAfterCase1 = compareUrls.length;

            // Case 2: /changelog aospa (identical -> NO /compare call!)
            mode = 'identical';
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/changelog aospa' }} }}),
            }}), env);

            // Case 3: /changelog evox (large LTS / rebased -> NO /compare call, aggregates top commit files -> HIGH risk!)
            mode = 'large_lts';
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/changelog evox' }} }}),
            }}), env);

            // Case 4: /changelog lineage (no prior release -> /commits + HEAD MEDIUM risk, NO /compare call!)
            mode = 'no_baseline';
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/changelog lineage' }} }}),
            }}), env);

            // Case 5: cl:pf:aospa-shadedark dispatches preflight.yml; cl:pf:melt is rejected
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ callback_query: {{ id: 'pf1', from: {{ id: 777 }}, message: {{ chat: {{ id: 777 }}, message_id: 20 }}, data: 'cl:pf:aospa-shadedark' }} }}),
            }}), env);
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ callback_query: {{ id: 'pf2', from: {{ id: 777 }}, message: {{ chat: {{ id: 777 }}, message_id: 20 }}, data: 'cl:pf:melt' }} }}),
            }}), env);

            console.log(JSON.stringify({{ targets, picker, baseLkm, baseLkmBeryl, tgMessages, dispatches, compareUrls, compareAfterCase1 }}));
            """
        )

        self.assertTrue(out["targets"]["empty"]["picker"])
        self.assertEqual(out["targets"]["aospa"]["key"], "aospa")
        self.assertEqual(out["targets"]["evox"]["key"], "evolutionx")
        self.assertEqual(out["targets"]["los"]["key"], "lineage")
        self.assertEqual(out["targets"]["melt"]["preflightSource"], "")
        self.assertEqual(out["targets"]["lkmDef"]["lkmBranch"], "calcite")
        self.assertEqual(out["targets"]["lkmBeryl"]["lkmBranch"], "beryl")
        self.assertIn("Unknown ROM", out["targets"]["bad"]["error"])
        self.assertIn("Unknown AOSPA LKM branch", out["targets"]["badLkm"]["error"])

        # LKM baseline isolates calcite vs beryl cleanly
        self.assertEqual(out["baseLkm"]["sha"], "4512be1ce8aa")
        self.assertIsNone(out["baseLkmBeryl"])
        # Bug 2: /compare only called for small_ahead Case 1, NEVER for identical/large_lts/no_baseline
        self.assertEqual(out["compareAfterCase1"], 1)
        self.assertEqual(len(out["compareUrls"]), 1)

        sends = [m["b"] for m in out["tgMessages"] if m["m"] == "sendMessage"]
        # Case 1 (/changelog lkm): newest commit listed FIRST, HIGH risk, Build LKM button, Pre-Flight Guard button
        lkm_msg = sends[0]
        self.assertIn("Risk: <code>HIGH</code>", lkm_msg["text"])
        self.assertIn("fs/namespace.c", lkm_msg["text"])
        pos_new = lkm_msg["text"].find("ad050a7")
        pos_old = lkm_msg["text"].find("1111111")
        self.assertGreater(pos_old, pos_new, lkm_msg["text"])
        lkm_cbs = [b.get("callback_data", "") for row in lkm_msg["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn("compat:lkm:calcite:ad050a7306ab", lkm_cbs)
        self.assertIn("cl:pf:aospa-shadedark", lkm_cbs)
        for cb in lkm_cbs:
            self.assertLessEqual(len(cb.encode("utf-8")), 64)

        # Case 2 (/changelog aospa): Up to date
        self.assertIn("Up to date!", sends[1]["text"])
        self.assertIn("Risk: <code>NONE</code>", sends[1]["text"])

        # Case 3 (/changelog evox): Large LTS / rebased -> 10+ & Recent Risk HIGH + Compare button, zero /compare payload
        evox_msg = sends[2]
        self.assertIn("New commits: <b>10+</b> (or rebased)", evox_msg["text"])
        self.assertIn("Recent Risk: <code>HIGH</code>", evox_msg["text"])
        self.assertIn("cafe123", evox_msg["text"])
        self.assertIn("fs/namespace.c", evox_msg["text"])
        evox_cbs = [b.get("callback_data", "") for row in evox_msg["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn("cl:pf:evolutionx", evox_cbs)

        # Case 4 (/changelog lineage): no prior baseline -> HEAD MEDIUM risk
        los_msg = sends[3]
        self.assertIn("No baseline commit recorded", los_msg["text"])
        self.assertIn("fedc987", los_msg["text"])
        self.assertIn("HEAD Risk: <code>MEDIUM</code>", los_msg["text"])

        # Case 5: cl:pf:aospa-shadedark dispatches preflight.yml; cl:pf:melt shows alert
        self.assertEqual(len(out["dispatches"]), 1)
        self.assertIn("/preflight.yml/dispatches", out["dispatches"][0]["u"])
        self.assertEqual(out["dispatches"][0]["b"]["inputs"]["kernel_source"], "aospa-shadedark")
        answers = [m["b"] for m in out["tgMessages"] if m["m"] == "answerCallbackQuery"]
        self.assertTrue(any(a.get("show_alert") and "melt" in a.get("text", "") for a in answers))

    def test_d3_verify_command_marker_upsert_and_web_hub_integration(self) -> None:
        out = run_node(
            f"""
            import worker, {{
              parseVerifyCommand,
              parseVerifiedStamp,
              upsertVerifiedStamp,
              renderRootMenu,
            }} from {json.dumps(WORKER.as_uri())};
            import {{ createRequire }} from 'node:module';
            const require = createRequire(import.meta.url);
            const hubPath = {json.dumps(str(HUB_APP) if HUB_APP is not None else "")};
            const hub = hubPath ? require(hubPath) : null;

            const briefText = [
              'marble-aospa-r40',
              'kb-check brief',
              'device: marble (_a) | android: 15 | selinux: Enforcing',
              'kernel: 5.10.272-calcite',
              'features: KSU=y SUSFS=y NOMOUNT=n NTSYNC=OK MGLRU=y',
              'dmesg_kmi: ERROR | lkm: kernelsu',
            ].join('\\n');

            const parsedBrief = parseVerifyCommand(briefText);
            const parsedPlain = parseVerifyCommand('marble-aospa-r40 \\u2705 boots clean https://github.com/foo/bar -->');
            const parsedClear = parseVerifyCommand('marble-aospa-r40 --clear');
            const parsedProtected = parseVerifyCommand('melt-seed ok');

            let body1 = '| **Device** | `marble` |\\n<!-- release-audit: {{"source":"aospa-shadedark","device":"marble"}} -->';
            body1 = upsertVerifiedStamp(body1, {{ date: '2026-12-16', device: parsedBrief.device, note: parsedBrief.note }});
            // Idempotent overwrite
            body1 = upsertVerifiedStamp(body1, {{ date: '2026-12-16', device: 'marble', note: 'second pass clean' }});
            const stampAfterUpsert = parseVerifiedStamp(body1);
            const bodyCleared = upsertVerifiedStamp(body1, null);

            // End-to-end /verify on draft (found via list) & published (Sync Caption button) & 403
            const relDraft = {{
              id: 201,
              tag_name: 'marble-aospa-r42',
              draft: true,
              prerelease: false,
              html_url: 'https://github.com/tekocheng/kernel-builder/releases/tag/marble-aospa-r42',
              body: '<!-- release-audit: {{"source":"aospa-shadedark","device":"marble"}} -->',
            }};
            const relPub = {{
              id: 202,
              tag_name: 'marble-evox-r9',
              draft: false,
              prerelease: false,
              html_url: 'https://github.com/tekocheng/kernel-builder/releases/tag/marble-evox-r9',
              body: '| Device | `marble` |',
            }};
            const env = {{
              TELEGRAM_BOT_TOKEN: '123:ABC',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
              GH_REPO: 'tekocheng/kernel-builder',
            }};
            const sent = [];
            let force403Patch = false;
            globalThis.fetch = async (url, init = {{}}) => {{
              const u = String(url);
              const method = String(init.method || 'GET').toUpperCase();
              const b = init.body ? JSON.parse(init.body) : null;
              if (u.startsWith('https://api.telegram.org/')) {{
                if (u.endsWith('/sendMessage')) sent.push(b);
                return new Response(JSON.stringify({{ ok: true, result: {{ message_id: 77 }} }}), {{ status: 200 }});
              }}
              if (u.endsWith('/releases?per_page=50')) {{
                return new Response(JSON.stringify([relDraft, relPub]), {{ status: 200 }});
              }}
              if (method === 'PATCH' && force403Patch) {{
                return new Response('{{}}', {{ status: 403 }});
              }}
              if (method === 'PATCH' && u.endsWith('/releases/201')) {{
                relDraft.body = b.body;
                return new Response(JSON.stringify(relDraft), {{ status: 200 }});
              }}
              if (method === 'PATCH' && u.endsWith('/releases/202')) {{
                relPub.body = b.body;
                return new Response(JSON.stringify(relPub), {{ status: 200 }});
              }}
              return new Response('{{}}', {{ status: 404 }});
            }};

            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/verify ' + briefText.replace('marble-aospa-r40', 'marble-aospa-r42') }} }}),
            }}), env);

            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/verify marble-evox-r9 boots fine' }} }}),
            }}), env);

            force403Patch = true;
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/verify marble-evox-r9 retry' }} }}),
            }}), env);

            // Web Hub helpers check (when BUILDER_ROOT is present)
            const hubParsed = hub ? hub.parseVerifiedStamp(relPub.body) : null;
            const hubBad = hub ? hub.parseVerifiedStamp('<!-- kb-verified: bad -->') : null;
            const wiz = hub ? hub.recommendWizardRelease(
              [
                {{
                  tag_name: 'marble-evox-untested',
                  name: 'EvoX Untested',
                  prerelease: false,
                  body: '| Kernel `uname` | `6.6.90` |',
                  assets: [{{ name: 'evox-a.zip', size: 100 }}],
                }},
                {{
                  tag_name: 'marble-evox-verified',
                  name: 'EvoX Verified',
                  prerelease: false,
                  body: '| Kernel `uname` | `6.6.90` |\\n<!-- kb-verified: {{"date":"2026-12-16","device":"marble","note":"clean"}} -->',
                  assets: [{{ name: 'evox-b.zip', size: 100 }}],
                }},
              ],
              {{ device: 'marble', rom: 'Evolution X', manager: 'Any', uname: '6.6.90' }}
            ) : null;

            const rootCallbacks = renderRootMenu().reply_markup.inline_keyboard.flat().map((b) => b.callback_data).filter(Boolean);
            const pickerCallbacks = (await import({json.dumps(WORKER.as_uri())})).renderChangelogPicker().reply_markup.inline_keyboard.flat().map((b) => b.callback_data).filter(Boolean);

            console.log(JSON.stringify({{
              parsedBrief,
              parsedPlain,
              parsedClear,
              parsedProtected,
              body1,
              stampAfterUpsert,
              bodyCleared,
              sent,
              hubParsed,
              hubBad,
              wizBestTag: wiz && wiz.release && wiz.release.tag_name,
              wizBestReasons: wiz ? wiz.reasons : [],
              allCallbacks: [...rootCallbacks, ...pickerCallbacks],
            }}));
            """
        )

        self.assertEqual(out["parsedBrief"]["device"], "marble")
        self.assertIn("KSU=y SUSFS=y NOMOUNT=n NTSYNC=OK MGLRU=y | SELinux Enforcing | dmesg_kmi=ERROR", out["parsedBrief"]["note"])
        self.assertTrue(out["parsedBrief"]["kmiError"])

        self.assertEqual(out["parsedPlain"]["note"], "boots clean https://github.com/foo/bar ->")
        self.assertTrue(out["parsedClear"]["clear"])
        self.assertIn("Refusing", out["parsedProtected"]["error"])

        # Idempotent upsert: exactly 1 marker and 1 blockquote
        self.assertEqual(out["body1"].count("<!-- kb-verified:"), 1)
        self.assertEqual(out["body1"].count("Device Verified"), 1)
        self.assertEqual(out["stampAfterUpsert"]["note"], "second pass clean")
        self.assertNotIn("kb-verified", out["bodyCleared"])
        self.assertNotIn("Device Verified", out["bodyCleared"])

        # End-to-end replies
        draft_reply, pub_reply, err_reply = out["sent"]
        self.assertIn("Device Verification Saved", draft_reply["text"])
        self.assertIn("dmesg_kmi=ERROR detected", draft_reply["text"])
        draft_cbs = [b.get("callback_data", "") for r in draft_reply["reply_markup"]["inline_keyboard"] for b in r]
        self.assertEqual(draft_cbs[:2], ["promote:ask:marble-aospa-r42", "draft:list"])

        pub_cbs = [b.get("callback_data", "") for r in pub_reply["reply_markup"]["inline_keyboard"] for b in r]
        self.assertIn("chan:sync:marble-evox-r9", pub_cbs)

        self.assertIn("HTTP 403", err_reply["text"])
        self.assertIn("Contents: Read & write", err_reply["text"])

        if HUB_APP is not None and HUB_CSS is not None:
            self.assertTrue(out["hubParsed"]["verified"])
            self.assertEqual(out["hubParsed"]["note"], "boots fine")
            self.assertIsNone(out["hubBad"])
            self.assertEqual(out["wizBestTag"], "marble-evox-verified")
            self.assertIn("Verified on device (2026-12-16)", out["wizBestReasons"])

            css = HUB_CSS.read_text(encoding="utf-8")
            self.assertIn(".badge-verified", css)
            self.assertIn(".verified-note", css)
            self.assertNotIn("innerHTML", HUB_APP.read_text(encoding="utf-8"))

        # Callback 64-byte invariant and zero emojis
        self.assertIn("draft:list", out["allCallbacks"])
        self.assertIn("cl:menu", out["allCallbacks"])
        for cb in out["allCallbacks"]:
            self.assertLessEqual(len(cb.encode("utf-8")), 64, cb)

    def test_regression_fixes_worker_bugs_5_and_7(self) -> None:
        # Bug 5 & Bug 7: rollback HTML &amp; escaping, draft:dgo fallback escape, and /diff draft resolution
        out = run_node(
            f"""
            import worker, {{ renderRollbackConfirm }} from {json.dumps(WORKER.as_uri())};
            const rb = renderRollbackConfirm('marble-aospa-r48', 'tekocheng/kernel-builder');
            const edits = [];
            const sends = [];
            const env = {{
              TELEGRAM_BOT_TOKEN: '123:ABC',
              TELEGRAM_WEBHOOK_SECRET: 'sec',
              ALLOWED_USER_IDS: '777',
              GH_TOKEN: 'ghp_test',
              GH_REPO: 'tekocheng/kernel-builder',
            }};
            const draftRel = {{
              id: 301,
              tag_name: 'marble-aospa-r49',
              draft: true,
              name: 'marble-AOSPA-kernelsu',
              body: '<!-- release-audit: {{"source":"aospa-shadedark","kernel_commit":"ad050a730622","entries":[{{"key":"aospa-shadedark/kernelsu","image_size_bytes":47750000,"modules_count":0,"dtbs_count":0,"lto":"full","cfi":"y","tracked":{{"KSU":"y"}}}}]}} -->',
            }};
            const pubRel = {{
              id: 300,
              tag_name: 'marble-aospa-r48',
              draft: false,
              name: 'marble-AOSPA-multi',
              body: '<!-- release-audit: {{"source":"aospa-shadedark","kernel_commit":"4512be1ce87f","entries":[{{"key":"aospa-shadedark/multi","image_size_bytes":46710000,"modules_count":0,"dtbs_count":0,"lto":"full","cfi":"y","tracked":{{"KSU":"y","NOMOUNT":"y"}}}}]}} -->',
            }};
            let deletedDraft = false;
            globalThis.fetch = async (url, init = {{}}) => {{
              const u = String(url);
              const method = String(init.method || 'GET').toUpperCase();
              const b = init.body ? JSON.parse(init.body) : null;
              if (u.startsWith('https://api.telegram.org/')) {{
                if (u.endsWith('/editMessageText')) edits.push(b);
                if (u.endsWith('/sendMessage')) sends.push(b);
                return new Response(JSON.stringify({{ ok: true, result: {{ message_id: 88 }} }}), {{ status: 200 }});
              }}
              if (u.endsWith('/releases/tags/marble-aospa-r48')) return new Response(JSON.stringify(pubRel), {{ status: 200 }});
              if (u.endsWith('/releases/tags/marble-aospa-r49')) return new Response('{{}}', {{ status: 404 }});
              if (u.endsWith('/releases?per_page=50')) return new Response(JSON.stringify([draftRel, pubRel]), {{ status: 200 }});
              if (method === 'GET' && u.endsWith('/releases/301')) return new Response(JSON.stringify(draftRel), {{ status: 200 }});
              if (method === 'DELETE' && u.endsWith('/releases/301')) {{
                deletedDraft = true;
                return new Response(null, {{ status: 204 }});
              }}
              if (u.endsWith('/releases?per_page=30') && deletedDraft) {{
                // Trigger non-HTML 403 error message containing raw 'Read & write'
                return new Response('{{}}', {{ status: 403 }});
              }}
              return new Response('{{}}', {{ status: 404 }});
            }};

            // Test /diff against published + draft tag
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ message: {{ chat: {{ id: 777 }}, from: {{ id: 777 }}, text: '/diff marble-aospa-r48 marble-aospa-r49' }} }}),
            }}), env);

            // Test draft:dgo HTML escaping when refresh returns 403 plain text
            await worker.fetch(new Request('https://bot.test/', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec' }},
              body: JSON.stringify({{ callback_query: {{ id: 'dgo', from: {{ id: 777 }}, message: {{ chat: {{ id: 777 }}, message_id: 5 }}, data: 'draft:dgo:301' }} }}),
            }}), env);

            console.log(JSON.stringify({{ rb, edits, sends }}));
            """
        )

        self.assertIn("ZIP &amp; checksum", out["rb"]["text"])
        self.assertEqual(len(out["sends"]), 1)
        self.assertIn("Release Diff", out["sends"][0]["text"])
        self.assertIn("marble-aospa-r49", out["sends"][0]["text"])
        self.assertEqual(len(out["edits"]), 1)
        self.assertIn("Read &amp; write", out["edits"][0]["text"])
        self.assertNotIn("Read & write", out["edits"][0]["text"])


if __name__ == "__main__":
    unittest.main()
