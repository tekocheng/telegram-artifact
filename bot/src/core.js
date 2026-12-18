/**
 * Shared Worker runtime helpers: config normalization, auth, formatting, and GitHub/Telegram clients.
 */

export const DEFAULT_REPO = "tekocheng/kernel-builder";

export const DEFAULT_TELEGRAM_REPO = "tekocheng/telegram-artifact";

export const TELEGRAM_REPO_WORKFLOWS = new Set(["news-feed.yml", "promote-kernelab.yml"]);

export const DEFAULT_REF = "main";

export const USER_AGENT = "kernel-builder-tg-worker";

export const ACTIVE_RUN_STATUSES = new Set(["queued", "in_progress", "waiting", "pending", "requested"]);

export const CHANNEL_STATE_TAG = "telegram-channel-state";

export const NEWS_STATE_TAG = "telegram-news-state";

export const LICENSE_STATE_TAG = "kernelab-pro-licenses";

export const PUBLIC_GITHUB_URL_RE = /https?:\/\/[^\s<>"']*?(?:github\.com|githubusercontent\.com|github\.io)[^\s<>"']*/i;

export const EMOJI_STRIP_RE = /[\u{1F000}-\u{1FAFF}\u2139\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]/gu;

export async function timingSafeEqual(a, b) {
  const sa = String(a || "");
  const sb = String(b || "");
  const enc = new TextEncoder();
  const bytesA = enc.encode(sa);
  const bytesB = enc.encode(sb);
  const nonEmpty = sa.length > 0 && sb.length > 0;

  if (globalThis.crypto && globalThis.crypto.subtle && typeof globalThis.crypto.subtle.digest === "function") {
    const [digA, digB] = await Promise.all([
      globalThis.crypto.subtle.digest("SHA-256", bytesA),
      globalThis.crypto.subtle.digest("SHA-256", bytesB),
    ]);
    if (typeof globalThis.crypto.subtle.timingSafeEqual === "function") {
      return Boolean(globalThis.crypto.subtle.timingSafeEqual(digA, digB)) && nonEmpty;
    }
    const uA = new Uint8Array(digA);
    const uB = new Uint8Array(digB);
    let diff = 0;
    for (let i = 0; i < uA.length; i += 1) {
      diff |= uA[i] ^ uB[i];
    }
    return diff === 0 && nonEmpty;
  }

  const maxLen = Math.max(bytesA.length, bytesB.length, 32);
  let diff = bytesA.length ^ bytesB.length;
  for (let i = 0; i < maxLen; i += 1) {
    const ba = i < bytesA.length ? bytesA[i] : 0;
    const bb = i < bytesB.length ? bytesB[i] : 0;
    diff |= ba ^ bb;
  }
  return diff === 0 && nonEmpty;
}

export async function verifyWebhookSecret(request, env) {
  const expected = String((env && env.TELEGRAM_WEBHOOK_SECRET) || "").trim();
  if (!expected) return false;
  const provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "";
  return timingSafeEqual(provided, expected);
}

export function getAllowedUserIds(env) {
  const raw = String((env && env.ALLOWED_USER_IDS) || "").trim();
  if (!raw) return [];
  return raw
    .split(/[\s,;]+/)
    .map((s) => s.trim())
    .filter((s) => /^\d+$/.test(s));
}

export function isAllowedUser(userId, env) {
  if (userId === undefined || userId === null) return false;
  const target = String(userId).trim();
  if (!/^\d+$/.test(target)) return false;
  return getAllowedUserIds(env).includes(target);
}

export function repoFromEnv(env) {
  let raw = String((env && env.GH_REPO) || DEFAULT_REPO).trim();
  if (!raw) return DEFAULT_REPO;
  raw = raw
    .replace(/^https?:\/\/github\.com\//i, "")
    .replace(/^\/+|\/+$/g, "")
    .replace(/\.git$/i, "");
  if (!/^[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+$/.test(raw)) {
    throw new Error(`Invalid GH_REPO ('${raw}'); use owner/repo format.`);
  }
  return raw;
}

export function telegramRepoFromEnv(env) {
  let raw = String((env && env.TELEGRAM_REPO) || DEFAULT_TELEGRAM_REPO).trim();
  if (!raw) return DEFAULT_TELEGRAM_REPO;
  raw = raw
    .replace(/^https?:\/\/github\.com\//i, "")
    .replace(/^\/+|\/+$/g, "")
    .replace(/\.git$/i, "");
  if (!/^[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+$/.test(raw)) {
    throw new Error(`Invalid TELEGRAM_REPO ('${raw}'); use owner/repo format.`);
  }
  return raw;
}

export function workflowTargetRepo(env, workflow, explicitRepo = "") {
  const custom = String(explicitRepo || "").trim();
  if (custom) return custom;
  if (TELEGRAM_REPO_WORKFLOWS.has(String(workflow || "").trim())) {
    return telegramRepoFromEnv(env);
  }
  return repoFromEnv(env);
}

export function sanitizeError(err, env) {
  let msg = err && err.message ? String(err.message) : String(err || "Unknown error");
  for (const secret of [
    env && env.GH_TOKEN,
    env && env.TELEGRAM_BOT_TOKEN,
    env && env.TELEGRAM_WEBHOOK_SECRET,
    env && env.LICENSE_ED25519_PRIVATE_KEY,
  ]) {
    const s = String(secret || "").trim();
    if (s && s.length >= 6) {
      msg = msg.split(s).join("[redacted]");
    }
  }
  return msg.slice(0, 180);
}

export function refFromEnv(env) {
  return String((env && env.GH_REF) || DEFAULT_REF).trim() || DEFAULT_REF;
}

export function telegramRefFromEnv(env) {
  return String((env && env.TELEGRAM_REF) || DEFAULT_REF).trim() || DEFAULT_REF;
}

export async function ghFetch(env, path, init = {}) {
  const token = String(env.GH_TOKEN || "").trim();
  if (!token) throw new Error("GH_TOKEN is not configured in Cloudflare Worker Secrets.");
  const url = `https://api.github.com${path}`;
  return fetch(url, {
    ...init,
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${token}`,
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": USER_AGENT,
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...(init.headers || {}),
    },
  });
}

export async function fetchGitHubPublicFallback(env, path) {
  let res = await ghFetch(env, path);
  // Fine-grained PATs with Actions-only scope get HTTP 403 on /releases even on public repos;
  // retry anonymously so public repositories work out of the box.
  if (res.status === 403) {
    const anon = await fetch(`https://api.github.com${path}`, {
      headers: {
        Accept: "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
      },
    });
    if (anon.ok) res = anon;
  }
  return res;
}

export async function dispatchWorkflow(env, payload) {
  const workflow = String((payload && payload.workflow) || "").trim();
  const explicitRepo = String((payload && payload.repo) || "").trim();
  const repo = workflowTargetRepo(env, workflow, explicitRepo);
  const tgRepo = telegramRepoFromEnv(env);
  const ghRepo = repoFromEnv(env);
  const isTelegramTarget =
    TELEGRAM_REPO_WORKFLOWS.has(workflow) ||
    (repo === tgRepo && (tgRepo !== ghRepo || explicitRepo === tgRepo));
  const ref = isTelegramTarget ? telegramRefFromEnv(env) : refFromEnv(env);
  const res = await ghFetch(
    env,
    `/repos/${repo}/actions/workflows/${encodeURIComponent(workflow)}/dispatches`,
    {
      method: "POST",
      body: JSON.stringify({ ref, inputs: payload.inputs }),
    }
  );
  if (res.status === 204 || res.ok) {
    return { ok: true, actionsUrl: `https://github.com/${repo}/actions/workflows/${workflow}` };
  }
  let detail = `HTTP ${res.status}`;
  try {
    const body = await res.json();
    if (body && body.message) detail = `${detail}: ${body.message}`;
  } catch {
    // ignore
  }
  return { ok: false, error: detail };
}

export async function cancelWorkflowRun(env, runId) {
  const repo = repoFromEnv(env);
  const res = await ghFetch(env, `/repos/${repo}/actions/runs/${encodeURIComponent(runId)}/cancel`, {
    method: "POST",
  });
  if (res.status === 202 || res.ok) return { ok: true };
  return { ok: false, error: `HTTP ${res.status}` };
}

export async function tgApi(env, method, body) {
  const token = String(env.TELEGRAM_BOT_TOKEN || "").trim();
  if (!token) return null;
  const res = await fetch(`https://api.telegram.org/bot${token}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => null);
  if (
    data &&
    data.ok === false &&
    body &&
    body.parse_mode &&
    /can't parse entities|unsupported start tag/i.test(String(data.description || "")) &&
    (method === "sendMessage" || method === "editMessageText" || method === "editMessageCaption")
  ) {
    const stripHtml = (s) =>
      s
        .replace(/<\/?(?:b|i|u|s|code|pre|blockquote|a)(?:\s[^>]*)?>/gi, "")
        .replace(/&lt;/g, "<")
        .replace(/&gt;/g, ">")
        .replace(/&quot;/g, '"')
        .replace(/&amp;/g, "&");
    const plainBody = { ...body };
    delete plainBody.parse_mode;
    if (typeof plainBody.text === "string") {
      plainBody.text = stripHtml(plainBody.text);
    }
    if (typeof plainBody.caption === "string") {
      plainBody.caption = stripHtml(plainBody.caption);
    }
    const retryRes = await fetch(`https://api.telegram.org/bot${token}/${method}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(plainBody),
    });
    return retryRes.json().catch(() => null);
  }
  return data;
}

export function escapeHtml(s) {
  return String(s || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function fmtMiB(bytes) {
  if (!bytes || bytes <= 0) return "0 MiB";
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

export function fmtSignedMiB(deltaBytes) {
  const sign = deltaBytes >= 0 ? "+" : "-";
  return `${sign}${(Math.abs(deltaBytes) / (1024 * 1024)).toFixed(2)} MiB`;
}

export function fmtSignedInt(delta) {
  return delta >= 0 ? `+${delta}` : String(delta);
}

export function fmtDuration(startIso, endIso) {
  if (!startIso || !endIso) return "";
  const ms = Date.parse(endIso) - Date.parse(startIso);
  if (!Number.isFinite(ms) || ms < 0) return "";
  const sec = Math.round(ms / 1000);
  if (sec < 60) return `${sec}s`;
  const mins = Math.floor(sec / 60);
  const rem = sec % 60;
  return `${mins}m ${rem}s`;
}

export function fmtDurationSec(sec) {
  if (!Number.isFinite(sec) || sec < 0) return "-";
  const total = Math.round(sec);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (m > 0) return `${m}m ${String(s).padStart(2, "0")}s`;
  return `${s}s`;
}

export function fmtAgeShort(isoStr, nowMs = Date.now()) {
  const ms = Date.parse(String(isoStr || ""));
  if (!Number.isFinite(ms) || ms <= 0) return "n/a";
  const sec = Math.max(0, Math.round((nowMs - ms) / 1000));
  if (sec < 60) return `${sec}s`;
  const mins = Math.floor(sec / 60);
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 48) return `${hrs}h`;
  return `${Math.floor(hrs / 24)}d`;
}

export function utf8ByteLen(s) {
  return new TextEncoder().encode(String(s || "")).length;
}

export function normalizeGhRepoSlug(raw) {
  const s = String(raw || "").trim().replace(/^https?:\/\/(?:www\.)?github\.com\//i, "").replace(/\.git$/i, "").replace(/^\/+|\/+$/g, "");
  return /^[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+$/.test(s) ? s : "";
}

export function stripNewsEmojis(text) {
  return String(text || "").replace(/[\u{1F000}-\u{1FAFF}\u2139\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0E\uFE0F]/gu, "");
}

export function hasSelfRepoUrl(text, selfRepo) {
  const clean = String(selfRepo || "").trim().replace(/^\/+|\/+$/g, "");
  if (!clean || !clean.includes("/")) return false;
  const [owner, repo] = clean.split("/", 2);
  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const ghRe = new RegExp(`https?://[^\\s<>"']*?(?:github\\.com|githubusercontent\\.com)/${esc(owner)}/${esc(repo)}(?:[/?#]|$)`, "i");
  const pagesRe = new RegExp(`https?://${esc(owner)}\\.github\\.io/${esc(repo)}(?:[/?#]|$)`, "i");
  return ghRe.test(text) || pagesRe.test(text);
}

export function decodeBase64Utf8(b64) {
  const clean = String(b64 || "").replace(/\s+/g, "");
  if (!clean) return "";
  const bin = atob(clean);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    bytes[i] = bin.charCodeAt(i);
  }
  return new TextDecoder("utf-8").decode(bytes);
}

export function isProtectedInternalTag(tag) {
  const clean = String(tag || "").trim().toLowerCase();
  return (
    clean === "melt-seed" ||
    clean === CHANNEL_STATE_TAG ||
    clean === NEWS_STATE_TAG ||
    clean === LICENSE_STATE_TAG
  );
}

export function statusIcon(run) {
  if (run.status === "queued" || run.status === "waiting" || run.status === "pending") return "[WAIT]";
  if (run.status === "in_progress") return "[RUN]";
  if (run.conclusion === "success") return "[OK]";
  if (run.conclusion === "cancelled") return "[CANCEL]";
  if (run.conclusion === "failure") return "[FAIL]";
  return "[INFO]";
}
