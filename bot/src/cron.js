/**
 * Cloudflare Worker scheduled cron trigger handler with token expiry warning alerts.
 */

import {
  dispatchWorkflow,
  getAllowedUserIds,
  ghFetch,
  telegramRepoFromEnv,
  stripNewsEmojis,
  tgApi,
} from "./core.js";
import { parseTokenExpiryHeader } from "./ops_health.js";

export async function notifyAdminCronAlert(env, text) {
  const token = String((env && env.TELEGRAM_BOT_TOKEN) || "").trim();
  const adminIds = getAllowedUserIds(env);
  if (!token || adminIds.length === 0 || !String(text || "").trim()) return;
  for (const chatId of adminIds) {
    try {
      await tgApi(env, "sendMessage", {
        chat_id: chatId,
        text: stripNewsEmojis(text),
        disable_web_page_preview: true,
      });
    } catch {
      // ignore alert delivery failure inside cron
    }
  }
}

export function createCron({ parseTokenExpiryHeader: parseExpFn = parseTokenExpiryHeader, summarizeHealth: _summarizeHealth } = {}) {
  const resolveTokenExpiry = typeof parseExpFn === "function" ? parseExpFn : parseTokenExpiryHeader;

  async function handleScheduledCron(event, env, nowMs = Date.now()) {
    if (!env || !String(env.GH_TOKEN || "").trim()) {
      return { ok: false, skipped: true, reason: "missing GH_TOKEN" };
    }
    if (String(env.NEWS_CRON_ENABLED || "").trim().toLowerCase() === "false") {
      return { ok: true, skipped: true, reason: "NEWS_CRON_ENABLED=false" };
    }

    const repo = telegramRepoFromEnv(env);
    let tokenExpiry = null;
    try {
      const runsRes = await ghFetch(
        env,
        `/repos/${repo}/actions/workflows/news-feed.yml/runs?per_page=3`
      );
      const expHdr = runsRes.headers && runsRes.headers.get("github-authentication-token-expiration");
      tokenExpiry = resolveTokenExpiry(expHdr, nowMs);
      if (runsRes.ok) {
        const data = await runsRes.json();
        const runs = Array.isArray(data && data.workflow_runs) ? data.workflow_runs : [];
        const activeStates = new Set(["queued", "in_progress", "waiting", "pending", "requested"]);
        if (runs.some((r) => r && activeStates.has(String(r.status || "").toLowerCase()))) {
          return { ok: true, skipped: true, reason: "run already active" };
        }
        const latestSuccess = runs.find(
          (r) =>
            r &&
            String(r.status || "").toLowerCase() === "completed" &&
            String(r.conclusion || "").toLowerCase() === "success"
        );
        if (latestSuccess) {
          const ts = Date.parse(String(latestSuccess.created_at || latestSuccess.updated_at || ""));
          if (Number.isFinite(ts) && nowMs >= ts && nowMs - ts < 15 * 60 * 1000) {
            return { ok: true, skipped: true, reason: "recent run within 15m" };
          }
        }
      }
    } catch {
      // Fail open if run-history pre-check fails transiently.
    }

    if (tokenExpiry && (tokenExpiry.status === "expiring" || tokenExpiry.status === "expired") && new Date(nowMs).getUTCHours() === 2) {
      await notifyAdminCronAlert(
        env,
        `Token Expiry Alert (${repo})\nGH_TOKEN ${tokenExpiry.status.toUpperCase()}: ${tokenExpiry.daysLeft < 0 ? "already expired" : `${tokenExpiry.daysLeft} day(s) remaining`} (expires ${tokenExpiry.isoDate} UTC).`
      );
    }

    const dispatched = await dispatchWorkflow(env, {
      workflow: "news-feed.yml",
      inputs: {
        action: "poll",
        feed_id: "",
        dry_run: "false",
        force_post: "false",
        seed_only: "false",
        scheduled_trigger: "true",
      },
    });
    if (!dispatched.ok) {
      console.error("Scheduled cron dispatch failed:", dispatched.error || "unknown error");
      await notifyAdminCronAlert(env, `Worker Cron dispatch failed for news-feed.yml (${repo}): ${dispatched.error || "unknown"}`);
    }
    return {
      ok: dispatched.ok,
      skipped: false,
      cron: String((event && event.cron) || ""),
      ...(tokenExpiry ? { tokenExpiry } : {}),
      ...(dispatched.ok ? { actionsUrl: dispatched.actionsUrl } : { error: dispatched.error }),
    };
  }

  return { notifyAdminCronAlert, handleScheduledCron };
}

export const { handleScheduledCron } = createCron();
