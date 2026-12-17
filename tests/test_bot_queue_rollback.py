"""Unit tests for Telegram Bot /queue control & /rollback 2-step workflow (Patch 0009)."""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is required to test bot/worker.js")
class TestBotQueueRollback(unittest.TestCase):
    def test_queue_dedup_and_summary(self) -> None:
        script = """
import { findStaleDuplicateRuns, summarizeQueueRuns } from './bot/worker.js';

const now = Date.parse('2026-12-12T12:10:00Z');
const runs = [
  { id: 101, run_number: 10, workflow_id: 1, name: 'Build Kernel AOSP', head_branch: 'main', status: 'in_progress', created_at: '2026-12-12T12:00:00Z', html_url: 'https://github.com/o/r/actions/runs/101' },
  { id: 102, run_number: 11, workflow_id: 1, name: 'Build Kernel AOSP', head_branch: 'main', status: 'queued', created_at: '2026-12-12T12:05:00Z', html_url: 'https://github.com/o/r/actions/runs/102' },
  { id: 103, run_number: 5, workflow_id: 2, name: 'Build Kernel AOSPA', head_branch: 'main', status: 'in_progress', created_at: '2026-12-12T12:02:00Z', html_url: 'https://github.com/o/r/actions/runs/103' },
  { id: 104, run_number: 9, workflow_id: 1, name: 'Build Kernel AOSP', head_branch: 'main', status: 'completed', created_at: '2026-12-12T11:00:00Z' },
];

const stale = findStaleDuplicateRuns(runs);
if (stale.length !== 1 || stale[0].id !== 101) {
  throw new Error('Expected run 101 to be stale duplicate, got: ' + JSON.stringify(stale));
}

const view = summarizeQueueRuns(runs, 'tekocheng/kernel-builder', now);
if (!view.text.includes('Active: <b>3</b> (1 stale duplicate)')) {
  throw new Error('Missing stale duplicate header: ' + view.text);
}
if (!view.text.includes('[STALE DUP]')) {
  throw new Error('Missing [STALE DUP] marker: ' + view.text);
}
const flatButtons = view.reply_markup.inline_keyboard.flat();
if (!flatButtons.some((b) => b.callback_data === 'queue:dedup')) {
  throw new Error('Missing queue:dedup button');
}
if (!flatButtons.some((b) => b.callback_data === 'queue:cancel:101')) {
  throw new Error('Missing queue:cancel:101 button');
}
for (const btn of flatButtons) {
  if (btn.callback_data && new TextEncoder().encode(btn.callback_data).length > 64) {
    throw new Error('callback_data > 64 bytes: ' + btn.callback_data);
  }
}
console.log('QUEUE_OK');
"""
        assert NODE is not None
        res = subprocess.run([NODE, "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("QUEUE_OK", res.stdout)

    def test_rollback_candidates_confirm_and_webhook_dispatch(self) -> None:
        script = """
import worker, { isValidRollbackTag, summarizeRollbackCandidates, renderRollbackConfirm } from './bot/worker.js';

if (isValidRollbackTag('melt-seed')) throw new Error('melt-seed must be rejected');
if (isValidRollbackTag('../bad')) throw new Error('path traversal must be rejected');
if (!isValidRollbackTag('evo-marble-r42')) throw new Error('valid tag rejected');

const releases = [
  { tag_name: 'melt-seed', draft: false, published_at: '2026-12-12T00:00:00Z', body: '', assets: [] },
  { tag_name: 'draft-r99', draft: true, published_at: '2026-12-12T00:00:00Z', body: '', assets: [] },
  {
    tag_name: 'evo-marble-r42',
    draft: false,
    published_at: '2026-12-11T00:00:00Z',
    body: '<!-- release-audit:{"source":"evolutionx","entries":[{"kmi":{"status":"ok"}}]} -->',
    assets: [{ name: 'Kernel-EvoX.zip', size: 25000000 }],
  },
  {
    tag_name: 'aospa-marble-r40',
    draft: false,
    published_at: '2026-12-10T00:00:00Z',
    body: '<!-- release-audit:{"source":"aospa-shadedark","entries":[{"kmi":{"status":"ok"}}]} -->',
    assets: [{ name: 'Kernel-AOSPA.zip', size: 24000000 }],
  },
];

const listView = summarizeRollbackCandidates(releases, 'tekocheng/kernel-builder', 'evox');
if (!listView.text.includes('evo-marble-r42') || listView.text.includes('aospa-marble-r40') || listView.text.includes('melt-seed')) {
  throw new Error('Unexpected rollback filter output: ' + listView.text);
}
if (!listView.text.includes('KMI OK')) throw new Error('Missing KMI badge in rollback list: ' + listView.text);

const confirmView = renderRollbackConfirm('evo-marble-r42', 'tekocheng/kernel-builder');
if (!confirmView || !confirmView.text.includes('Confirm Rollback')) throw new Error('Bad confirm view');
const confirmBtns = confirmView.reply_markup.inline_keyboard.flat();
for (const btn of confirmBtns) {
  if (btn.callback_data && new TextEncoder().encode(btn.callback_data).length > 64) {
    throw new Error('callback_data > 64 bytes: ' + btn.callback_data);
  }
}

// End-to-end webhook test for rb:repost and queue:dedup with forum message_thread_id preservation
const calls = [];
globalThis.fetch = async (url, opts = {}) => {
  const u = String(url);
  const body = opts.body ? JSON.parse(opts.body) : null;
  calls.push({ url: u, method: opts.method || 'GET', body });
  if (u.includes('/actions/runs?per_page=30')) {
    return new Response(JSON.stringify({
      workflow_runs: [
        { id: 501, run_number: 1, workflow_id: 7, name: 'Build Kernel AOSP', head_branch: 'main', status: 'in_progress', created_at: '2026-12-12T10:00:00Z' },
        { id: 502, run_number: 2, workflow_id: 7, name: 'Build Kernel AOSP', head_branch: 'main', status: 'queued', created_at: '2026-12-12T10:05:00Z' },
      ]
    }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }
  if (u.includes('/cancel') || u.includes('/dispatches')) {
    return new Response(null, { status: 204 });
  }
  return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } });
};

const env = {
  TELEGRAM_BOT_TOKEN: '123:test',
  TELEGRAM_WEBHOOK_SECRET: 'sec123',
  ALLOWED_USER_IDS: '999',
  GH_TOKEN: 'ghp_test',
  GH_REPO: 'tekocheng/kernel-builder',
};

// 1) queue:dedup cancels older run 501
const reqDedup = new Request('https://worker.test/webhook', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec123' },
  body: JSON.stringify({
    callback_query: {
      id: 'cb1',
      from: { id: 999 },
      data: 'queue:dedup',
      message: { message_id: 10, chat: { id: -100123 }, message_thread_id: 77 },
    },
  }),
});
await worker.fetch(reqDedup, env);
if (!calls.some((c) => c.url.includes('/actions/runs/501/cancel'))) {
  throw new Error('Expected run 501 cancel call, got: ' + JSON.stringify(calls.map((c) => c.url)));
}

// 2) rb:repost dispatches promote-release.yml with force=true and preserves message_thread_id=77
calls.length = 0;
const reqRepost = new Request('https://worker.test/webhook', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec123' },
  body: JSON.stringify({
    callback_query: {
      id: 'cb2',
      from: { id: 999 },
      data: 'rb:repost:evo-marble-r42',
      message: { message_id: 11, chat: { id: -100123 }, message_thread_id: 77 },
    },
  }),
});
await worker.fetch(reqRepost, env);
const dispatchCall = calls.find((c) => c.url.includes('/workflows/promote-release.yml/dispatches'));
if (!dispatchCall || dispatchCall.body.inputs.force !== 'true' || dispatchCall.body.inputs.tag !== 'evo-marble-r42') {
  throw new Error('Bad promote dispatch: ' + JSON.stringify(dispatchCall));
}
const sendCall = calls.find((c) => c.url.includes('/sendMessage'));
if (!sendCall || sendCall.body.message_thread_id !== 77) {
  throw new Error('Expected message_thread_id=77 preserved: ' + JSON.stringify(sendCall));
}

// 3) rb:rebuild dispatches reproduce.yml
calls.length = 0;
const reqRebuild = new Request('https://worker.test/webhook', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': 'sec123' },
  body: JSON.stringify({
    callback_query: {
      id: 'cb3',
      from: { id: 999 },
      data: 'rb:rebuild:evo-marble-r42',
      message: { message_id: 12, chat: { id: -100123 }, message_thread_id: 77 },
    },
  }),
});
await worker.fetch(reqRebuild, env);
const reproCall = calls.find((c) => c.url.includes('/workflows/reproduce.yml/dispatches'));
if (!reproCall || reproCall.body.inputs.release_tag !== 'evo-marble-r42') {
  throw new Error('Bad reproduce dispatch: ' + JSON.stringify(reproCall));
}

console.log('ROLLBACK_OK');
"""
        assert NODE is not None
        res = subprocess.run([NODE, "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("ROLLBACK_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()
