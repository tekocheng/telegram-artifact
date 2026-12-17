/**
 * Telegram public channel state index, news feed status/controls, yank previews, and caption helpers.
 */

import {
  CHANNEL_STATE_TAG,
  NEWS_STATE_TAG,
  decodeBase64Utf8,
  escapeHtml,
  fetchGitHubPublicFallback,
  ghFetch,
  isProtectedInternalTag,
  repoFromEnv,
  telegramRepoFromEnv,
  stripNewsEmojis,
} from "./core.js";

export const CHANNEL_STATE_MARKER_RE = /<!--\s*telegram-channel-state:(\{[\s\S]*?\})\s*-->/;

export const NEWS_STATE_MARKER_RE = /<!--\s*telegram-news-state:(\{[\s\S]*?\})\s*-->/;

export const VALID_NEWS_FEED_RE = /^[a-z0-9][a-z0-9-]{0,31}$/;

const MAX_DISPLAY_ID_LEN = 40;
const MAX_SUMMARY_CHARS = 3900;

function capDisplayId(value, maxLen = MAX_DISPLAY_ID_LEN) {
  const raw = String(value || "");
  if (raw.length <= maxLen) return raw;
  return `${raw.slice(0, Math.max(1, maxLen - 3))}...`;
}

function truncateLinesToLimit(lines, maxChars = MAX_SUMMARY_CHARS, suffix = "... (truncated)") {
  const full = lines.join("\n").trim();
  if (full.length <= maxChars) return full;
  const budget = Math.max(0, maxChars - suffix.length - 1);
  const kept = [];
  let used = 0;
  for (const rawLine of lines) {
    const ln = String(rawLine);
    const cost = ln.length + (kept.length > 0 ? 1 : 0);
    if (used + cost > budget) break;
    kept.push(ln);
    used += cost;
  }
  while (kept.length > 0 && kept[kept.length - 1].trim() === "") {
    kept.pop();
  }
  if (kept.length === 0 && lines.length > 0) {
    kept.push(escapeHtml(String(lines[0]).replace(/<[^>]+>/g, "").slice(0, Math.min(120, budget))));
  }
  kept.push(suffix);
  return kept.join("\n");
}

export function parseChannelStateFromReleases(releases) {
  const list = Array.isArray(releases) ? releases : [];
  const stateRel = list.find((r) => r && String(r.tag_name || "").toLowerCase() === CHANNEL_STATE_TAG);
  if (!stateRel || !stateRel.body) {
    return { v: 1, updated_at: "", targets: {}, posts_by_tag: {} };
  }
  const body = String(stateRel.body);
  const m = body.match(CHANNEL_STATE_MARKER_RE);
  try {
    const parsed = JSON.parse(m ? m[1] : body);
    if (parsed && typeof parsed === "object") {
      return {
        v: parsed.v || 1,
        updated_at: String(parsed.updated_at || ""),
        targets: parsed.targets && typeof parsed.targets === "object" ? parsed.targets : {},
        posts_by_tag: parsed.posts_by_tag && typeof parsed.posts_by_tag === "object" ? parsed.posts_by_tag : {},
      };
    }
  } catch {
    // fall through to empty state
  }
  return { v: 1, updated_at: "", targets: {}, posts_by_tag: {} };
}

export function summarizeChannelState(state, repo) {
  const targets = state && state.targets && typeof state.targets === "object" ? state.targets : {};
  const postsByTag = state && state.posts_by_tag && typeof state.posts_by_tag === "object" ? state.posts_by_tag : {};
  const targetKeys = Object.keys(targets).sort();
  const lines = [`<b>Telegram Channel Manager</b> (${escapeHtml(repo)})`, ""];

  const trackedTags = [];
  const seenTags = new Set();

  if (targetKeys.length === 0) {
    lines.push("No promoted channel posts tracked yet.");
    lines.push("Promote a release with /promote &lt;tag&gt; to populate the live pinned index.");
  } else {
    for (const tkey of targetKeys.slice(0, 3)) {
      const t = targets[tkey] || {};
      const slots = t.slots && typeof t.slots === "object" ? t.slots : {};
      const slotKeys = Object.keys(slots).sort();
      const idxMid = t.index_message_id ? `#${t.index_message_id}` : "not pinned yet";
      const label = t.chat_username ? `@${t.chat_username}` : tkey;
      lines.push(`<b>Channel:</b> <code>${escapeHtml(label)}</code> (Index msg: <code>${escapeHtml(idxMid)}</code>)`);
      if (slotKeys.length === 0) {
        lines.push("- No active index slots.");
      } else {
        for (const sk of slotKeys.slice(0, 10)) {
          const slot = slots[sk] || {};
          const tag = String(slot.tag || "").trim();
          const title = String(slot.title || tag || sk);
          const mid = slot.message_id ? `#${slot.message_id}` : "";
          const when = String(slot.promoted_at || "").slice(0, 10);
          const meta = [mid, when].filter(Boolean).join(" | ");
          if (slot.link && String(slot.link).startsWith("https://t.me/")) {
            lines.push(`- <a href="${escapeHtml(slot.link)}">${escapeHtml(title)}</a> (${escapeHtml(meta || tag)})`);
          } else {
            lines.push(`- <b>${escapeHtml(title)}</b> (${escapeHtml(meta || tag)})`);
          }
          if (tag && !seenTags.has(tag)) {
            seenTags.add(tag);
            trackedTags.push(tag);
          }
        }
      }
      lines.push("");
    }
  }

  for (const tag of Object.keys(postsByTag)) {
    if (tag && !seenTags.has(tag)) {
      seenTags.add(tag);
      trackedTags.push(tag);
    }
  }

  if (state && state.updated_at) {
    lines.push(`State updated: <code>${escapeHtml(String(state.updated_at).replace("T", " ").replace("Z", " UTC"))}</code>`);
  }
  lines.push("Tip: /editcaption &lt;tag&gt; &lt;note&gt; or /editcaption &lt;tag&gt; --sync");

  const kb = [];
  for (const tag of trackedTags.slice(0, 6)) {
    const cb = `chan:tag:${tag}`;
    if (new TextEncoder().encode(cb).length <= 64) {
      kb.push([{ text: `Manage: ${tag.slice(0, 34)}`, callback_data: cb }]);
    }
  }
  kb.push([
    { text: "Refresh Index", callback_data: "chan:act:refresh-index" },
    { text: "Re-Pin Index", callback_data: "chan:act:repin-index" },
  ]);
  kb.push([
    { text: "Reload", callback_data: "chan:view" },
    { text: "Menu", callback_data: "menu:root" },
  ]);
  return { text: truncateLinesToLimit(lines), parse_mode: "HTML", reply_markup: { inline_keyboard: kb } };
}

export function summarizeChannelTag(state, tag) {
  const postsByTag = state && state.posts_by_tag && typeof state.posts_by_tag === "object" ? state.posts_by_tag : {};
  const posts = Array.isArray(postsByTag[tag]) ? postsByTag[tag] : [];
  const lines = [`<b>Channel Post: ${escapeHtml(tag)}</b>`, ""];
  let hasNote = false;
  if (posts.length === 0) {
    lines.push("No promoted channel message is recorded for this tag.");
  } else {
    for (const p of posts.slice(0, 5)) {
      const target = p.chat_username ? `@${p.chat_username}` : String(p.chat_id || "?");
      const mid = p.message_id ? `#${p.message_id}` : "?";
      lines.push(`- Target: <code>${escapeHtml(target)}</code> | Msg: <code>${escapeHtml(mid)}</code> (${escapeHtml(p.kind || "document")})`);
      if (p.file) lines.push(`  File: <code>${escapeHtml(p.file)}</code>`);
      if (p.slot_key) lines.push(`  Slot: <code>${escapeHtml(p.slot_key)}</code>`);
      if (p.custom_note) {
        hasNote = true;
        lines.push(`  Note: ${escapeHtml(p.custom_note)}`);
      }
      if (p.link && String(p.link).startsWith("https://t.me/")) {
        lines.push(`  Link: ${escapeHtml(p.link)}`);
      }
    }
  }
  lines.push("", `To set a custom note: <code>/editcaption ${escapeHtml(tag)} your note here</code>`);

  const kb = [];
  const syncCb = `chan:sync:${tag}`;
  const clrCb = `chan:clr:${tag}`;
  const rmAskCb = `chan:rmask:${tag}`;
  const row1 = [];
  if (new TextEncoder().encode(syncCb).length <= 64) {
    row1.push({ text: "Sync Caption", callback_data: syncCb });
  }
  if (hasNote && new TextEncoder().encode(clrCb).length <= 64) {
    row1.push({ text: "Clear Note", callback_data: clrCb });
  }
  if (row1.length > 0) kb.push(row1);
  if (new TextEncoder().encode(rmAskCb).length <= 64) {
    kb.push([{ text: "Remove From Index", callback_data: rmAskCb }]);
  }
  kb.push([
    { text: "Back to Channel", callback_data: "chan:view" },
    { text: "Menu", callback_data: "menu:root" },
  ]);
  return { text: lines.join("\n"), parse_mode: "HTML", reply_markup: { inline_keyboard: kb } };
}

export async function fetchChannelState(env) {
  const repo = repoFromEnv(env);
  for (let page = 1; page <= 4; page += 1) {
    const suffix = page === 1 ? "" : `&page=${page}`;
    const res = await ghFetch(env, `/repos/${repo}/releases?per_page=100${suffix}`);
    if (!res.ok) return { ok: false, status: res.status, state: null, repo };
    const releases = await res.json();
    if (!Array.isArray(releases) || releases.length === 0) break;
    const found = releases.find((r) => r && String(r.tag_name || "").toLowerCase() === CHANNEL_STATE_TAG);
    if (found) {
      return { ok: true, status: 200, state: parseChannelStateFromReleases([found]), repo };
    }
    if (releases.length < 100) break;
  }
  return { ok: true, status: 200, state: { v: 1, updated_at: "", targets: {}, posts_by_tag: {} }, repo };
}

export async function renderChannelMessage(env, tag = "") {
  const fetched = await fetchChannelState(env);
  if (!fetched.ok) {
    return {
      text: `Failed to read channel state (HTTP ${fetched.status}).`,
      reply_markup: { inline_keyboard: [[{ text: "Retry", callback_data: "chan:view" }]] },
    };
  }
  if (tag) {
    return summarizeChannelTag(fetched.state, tag);
  }
  return summarizeChannelState(fetched.state, fetched.repo);
}

export function parseNewsStateFromReleases(releases) {
  const list = Array.isArray(releases) ? releases : [];
  const empty = { v: 1, updated_at: "", feeds: {}, muted_feeds: [], directory_items: {}, directory_messages: {} };
  const stateRel = list.find((r) => r && String(r.tag_name || "").trim().toLowerCase() === NEWS_STATE_TAG);
  if (!stateRel || !stateRel.body) {
    return empty;
  }
  const body = String(stateRel.body);
  const m = body.match(NEWS_STATE_MARKER_RE);
  try {
    const parsed = JSON.parse(m ? m[1] : body);
    if (parsed && typeof parsed === "object") {
      return {
        v: parsed.v || 1,
        updated_at: String(parsed.updated_at || ""),
        feeds: parsed.feeds && typeof parsed.feeds === "object" ? parsed.feeds : {},
        muted_feeds: Array.isArray(parsed.muted_feeds)
          ? parsed.muted_feeds.map((x) => String(x || "").trim().toLowerCase()).filter(Boolean)
          : [],
        directory_items: parsed.directory_items && typeof parsed.directory_items === "object" ? parsed.directory_items : {},
        directory_messages:
          parsed.directory_messages && typeof parsed.directory_messages === "object" ? parsed.directory_messages : {},
      };
    }
  } catch {
    // fall through to empty news state
  }
  return empty;
}

export function parseNewsCommand(rest) {
  const tokens = String(rest || "").trim().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) {
    return { mode: "view", feedId: "" };
  }
  const first = tokens[0].toLowerCase();
  const second = tokens[1] ? tokens[1].toLowerCase() : "";

  if (first === "directory" || first === "dir") {
    const isDry = second === "dry" || second === "--dry";
    if (tokens.length > 2 || (tokens.length === 2 && !isDry)) {
      return { error: "Format: /news directory [dry]" };
    }
    return {
      workflow: "news-feed.yml",
      label: `Refresh APK & Tools Directory${isDry ? " (dry-run)" : ""}`,
      inputs: { action: "refresh-directory", feed_id: "", dry_run: isDry ? "true" : "false", force_post: "false", seed_only: "false" },
    };
  }

  if (first === "repin") {
    const isDry = second === "dry" || second === "--dry";
    if (tokens.length > 2 || (tokens.length === 2 && !isDry)) {
      return { error: "Format: /news repin [dry]" };
    }
    return {
      workflow: "news-feed.yml",
      label: `Re-Pin APK & Tools Directory${isDry ? " (dry-run)" : ""}`,
      inputs: { action: "repin-directory", feed_id: "", dry_run: isDry ? "true" : "false", force_post: "false", seed_only: "false" },
    };
  }

  if (first === "mute" || first === "unmute") {
    if (!second || tokens.length > 2 || !VALID_NEWS_FEED_RE.test(second)) {
      return { error: `Format: /news ${first} <feed_id>` };
    }
    return {
      workflow: "news-feed.yml",
      label: `${first === "mute" ? "Mute" : "Unmute"} Feed (${second})`,
      inputs: { action: first, feed_id: second, dry_run: "false", force_post: "false", seed_only: "false" },
    };
  }

  if (first === "force") {
    if (!second || tokens.length > 2 || !VALID_NEWS_FEED_RE.test(second)) {
      return { error: "Format: /news force <feed_id>" };
    }
    return {
      workflow: "news-feed.yml",
      label: `News Force Post (${second})`,
      inputs: { action: "poll", feed_id: second, dry_run: "false", force_post: "true", seed_only: "false" },
    };
  }

  if (first === "check" || first === "run" || first === "poll") {
    if (tokens.length > 2 || (second && !VALID_NEWS_FEED_RE.test(second))) {
      return { error: "Format: /news check [feed_id]" };
    }
    return {
      workflow: "news-feed.yml",
      label: second ? `News Check (${second})` : "News Check (All Feeds)",
      inputs: { action: "poll", feed_id: second, dry_run: "false", force_post: "false", seed_only: "false" },
    };
  }

  if (first === "dry" || first === "dry-run" || first === "--dry") {
    if (tokens.length > 2 || (second && !VALID_NEWS_FEED_RE.test(second))) {
      return { error: "Format: /news dry [feed_id]" };
    }
    return {
      workflow: "news-feed.yml",
      label: second ? `News Dry-Run (${second})` : "News Dry-Run (All Feeds)",
      inputs: { action: "poll", feed_id: second, dry_run: "true", force_post: "false", seed_only: "false" },
    };
  }

  if (first === "seed" || first === "--seed") {
    if (tokens.length > 2 || (second && !VALID_NEWS_FEED_RE.test(second))) {
      return { error: "Format: /news seed [feed_id]" };
    }
    return {
      workflow: "news-feed.yml",
      label: second ? `Seed News State (${second})` : "Seed News State (All Feeds)",
      inputs: { action: "poll", feed_id: second, dry_run: "false", force_post: "false", seed_only: "true" },
    };
  }

  if (tokens.length === 1 && VALID_NEWS_FEED_RE.test(first)) {
    return { mode: "view", feedId: first };
  }

  return { error: "Format: /news [check | dry [feed] | seed [feed] | force <feed> | mute <feed> | unmute <feed> | directory | repin | <feed>]" };
}

export function sanitizeAnnounceBody(body) {
  const cleanText = stripNewsEmojis(String(body || "")).replace(/[ \t]+\n/g, "\n").trim();
  if (!cleanText) {
    return { error: "Announcement message cannot be empty." };
  }
  if (cleanText.length > 3500) {
    return { error: "Announcement message is too long (max 3500 characters)." };
  }
  return { text: cleanText };
}

export function parseAnnounceCommand(rest, _selfRepo = "tekocheng/kernel-builder") {
  const raw = String(rest || "").trim();
  if (!raw) {
    return { error: "Format: /announce <channel|news> [--silent] <message>" };
  }
  const mTarget = raw.match(/^(channel|news)(?:\s+([\s\S]+))?$/i);
  if (!mTarget) {
    return { error: "First argument must be 'channel' or 'news'. Example: /announce channel Maintenance done." };
  }
  const target = mTarget[1].toLowerCase();
  let body = (mTarget[2] || "").trim();
  let silent = false;
  const mSilent = body.match(/^(?:--silent|silent)(?:\s+([\s\S]*))?$/i);
  if (mSilent) {
    silent = true;
    body = (mSilent[1] || "").trim();
  }
  const sanitized = sanitizeAnnounceBody(body);
  if (sanitized.error) return sanitized;
  return { target, silent, text: sanitized.text };
}

export function renderAnnounceConfirm(parsed) {
  const targetLabel = parsed.target === "channel" ? "channel (main build channel)" : "news (news channel / fallback)";
  const soundLabel = parsed.silent ? "silent" : "normal";
  return {
    text: [
      "<b>Confirm Announcement</b>",
      `Target: <code>${escapeHtml(targetLabel)}</code>`,
      `Sound: <code>${escapeHtml(soundLabel)}</code>`,
      "",
      `<pre>${escapeHtml(parsed.text)}</pre>`,
    ].join("\n"),
    parse_mode: "HTML",
    reply_markup: {
      inline_keyboard: [
        [
          { text: "Send Now", callback_data: `ann:go:${parsed.target}:${parsed.silent ? "1" : "0"}` },
          { text: "Cancel", callback_data: "ann:cancel" },
        ],
      ],
    },
  };
}

export function extractAnnounceFromPreviewMessage(msg) {
  const text = String((msg && msg.text) || "");
  const entities = Array.isArray(msg && msg.entities) ? msg.entities : [];
  const pre = entities.find((e) => e && e.type === "pre" && typeof e.offset === "number" && typeof e.length === "number");
  if (pre) {
    return text.slice(pre.offset, pre.offset + pre.length).trim();
  }
  const splitIdx = text.indexOf("\n\n");
  if (splitIdx !== -1) {
    return text.slice(splitIdx + 2).trim();
  }
  return "";
}

export function parseYankCommand(rest) {
  const raw = String(rest || "").trim();
  if (!raw) {
    return { error: "Format: /yank <tag> [reason] [--announce] [dry]" };
  }
  const tokens = raw.split(/\s+/);
  const tag = tokens.shift() || "";
  if (!/^[A-Za-z0-9._-]+$/.test(tag) || isProtectedInternalTag(tag) || tag.toLowerCase() === "latest") {
    return { error: `Invalid or protected release tag '${tag}'.` };
  }
  let announce = false;
  let dry = false;
  const reasonParts = [];
  for (const tok of tokens) {
    const low = tok.toLowerCase();
    if (low === "--announce" || low === "announce") {
      announce = true;
    } else if (low === "--dry" || low === "dry") {
      dry = true;
    } else {
      reasonParts.push(tok);
    }
  }
  let reason = stripNewsEmojis(reasonParts.join(" ")).replace(/[ \t]{2,}/g, " ").trim();
  if (!reason) reason = "Pulled by maintainer";
  if (reason.length > 200) reason = reason.slice(0, 197).trimEnd() + "...";
  return { tag, announce, dry, reason };
}

export function renderYankConfirm(parsed) {
  const modeLabel = parsed.dry ? "dry-run (preview only)" : "live (revert to draft + prune index)";
  const advLabel = parsed.announce ? "yes (post pull notice to channel)" : "no (silent)";
  return {
    text: [
      "<b>Confirm Release Yank</b>",
      `Tag: <code>${escapeHtml(parsed.tag)}</code>`,
      `Mode: <code>${escapeHtml(modeLabel)}</code>`,
      `Channel notice: <code>${escapeHtml(advLabel)}</code>`,
      "",
      `<pre>${escapeHtml(parsed.reason)}</pre>`,
    ].join("\n"),
    parse_mode: "HTML",
    reply_markup: {
      inline_keyboard: [
        [
          { text: "Confirm Yank", callback_data: `yank:go:${parsed.announce ? "1" : "0"}:${parsed.dry ? "1" : "0"}` },
          { text: "Cancel", callback_data: "yank:cancel" },
        ],
      ],
    },
  };
}

export function extractYankFromPreviewMessage(msg) {
  const rawText = String((msg && msg.text) || "");
  const entities = Array.isArray(msg && msg.entities) ? msg.entities : [];
  const pre = entities.find((e) => e && e.type === "pre" && typeof e.offset === "number" && typeof e.length === "number");
  let reason = pre ? rawText.slice(pre.offset, pre.offset + pre.length).trim() : "";

  const plainText = rawText
    .replace(/<\/?(?:b|code|pre|i|u|s|a)(?:\s+[^>]*)?>/gi, "")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&amp;/g, "&");

  const mTag = plainText.match(/^Tag:\s*([A-Za-z0-9._-]+)$/m);
  const tag = mTag ? mTag[1].trim() : "";
  if (!reason) {
    const splitIdx = plainText.indexOf("\n\n");
    if (splitIdx !== -1) reason = plainText.slice(splitIdx + 2).trim();
  }
  return { tag, reason: reason || "Pulled by maintainer" };
}

export function summarizeNewsState(state, feeds, repo, focusFeedId = "", meta = {}) {
  const feedList = Array.isArray(feeds) ? feeds.filter((f) => f && f.id) : [];
  const stateFeeds = state && state.feeds && typeof state.feeds === "object" ? state.feeds : {};
  const mutedSet = new Set(Array.isArray(state && state.muted_feeds) ? state.muted_feeds.map((x) => String(x).toLowerCase()) : []);
  const dirMsgs = state && state.directory_messages && typeof state.directory_messages === "object" ? state.directory_messages : {};
  const cleanFocus = String(focusFeedId || "").trim().toLowerCase();

  if (cleanFocus) {
    const cfg = feedList.find((f) => String(f.id).toLowerCase() === cleanFocus) || null;
    const stEntry = stateFeeds[cleanFocus] && typeof stateFeeds[cleanFocus] === "object" ? stateFeeds[cleanFocus] : null;
    if (!cfg && !stEntry) {
      return {
        text: `Unknown news feed <code>${escapeHtml(cleanFocus)}</code>.`,
        parse_mode: "HTML",
        reply_markup: {
          inline_keyboard: [[{ text: "Back to News", callback_data: "news:view" }]],
        },
      };
    }
    const isMuted = mutedSet.has(cleanFocus);
    const target = cfg && (cfg.repo || cfg.url) ? String(cfg.repo || cfg.url) : "-";
    const tags = cfg && Array.isArray(cfg.hashtags) ? cfg.hashtags.join(" ") : "-";
    const lines = [
      `<b>News Feed:</b> <code>${escapeHtml(cleanFocus)}</code>`,
      ...(cfg ? [`Title: ${escapeHtml(cfg.title || cleanFocus)} (${escapeHtml(cfg.type || "?")})`] : []),
      ...(cfg ? [`Status: ${cfg.enabled === false ? "disabled" : (isMuted ? "muted" : "enabled")}`] : []),
      ...(cfg && cfg.topic_id ? [`Topic ID: <code>${escapeHtml(cfg.topic_id)}</code>`] : []),
      ...(cfg && cfg.respect_quiet_hours ? ["Quiet hours: respected"] : []),
      `Source: <code>${escapeHtml(target)}</code>`,
      `Tags: <code>${escapeHtml(tags || "-")}</code>`,
      `Last item: <code>${escapeHtml(capDisplayId((stEntry && stEntry.last_id) || "none"))}</code>`,
      ...(stEntry && stEntry.last_title ? [`Headline: ${escapeHtml(stEntry.last_title)}`] : []),
      `Seen history: ${stEntry && Array.isArray(stEntry.seen_ids) ? stEntry.seen_ids.length : 0} items`,
      `Last posted: <code>${escapeHtml((stEntry && stEntry.last_posted_at) || "never")}</code>`,
      `Last checked: <code>${escapeHtml((stEntry && stEntry.last_checked_at) || "never")}</code>`,
      ...(stEntry && stEntry.last_error ? [`Last error: <code>${escapeHtml(stEntry.last_error)}</code>`] : []),
    ];
    return {
      text: truncateLinesToLimit(lines),
      parse_mode: "HTML",
      reply_markup: {
        inline_keyboard: [
          [
            { text: "Check Feed", callback_data: `news:run:${cleanFocus}` },
            { text: "Dry Run", callback_data: `news:dry:${cleanFocus}` },
          ],
          [
            { text: "Force Post Latest", callback_data: `news:force:${cleanFocus}` },
            isMuted
              ? { text: "Unmute Feed", callback_data: `news:unmute:${cleanFocus}` }
              : { text: "Mute Feed", callback_data: `news:mute:${cleanFocus}` },
          ],
          [
            { text: "Seed Feed", callback_data: `news:seed:${cleanFocus}` },
            { text: "Back to News", callback_data: "news:view" },
          ],
        ],
      },
    };
  }

  const enabledCount = feedList.filter((f) => f.enabled !== false && !mutedSet.has(String(f.id).toLowerCase())).length;
  const dirCount = Object.keys(dirMsgs).length;
  const lines = [
    "<b>Telegram News Feed</b>",
    `Repo: <code>${escapeHtml(repo)}</code>`,
    `Feeds: ${feedList.length} configured (${enabledCount} active${mutedSet.size ? `, ${mutedSet.size} muted` : ""})`,
    `Tools Directory: <code>${dirCount > 0 ? `pinned (${dirCount} target)` : "not created yet"}</code>`,
    `Updated: <code>${escapeHtml((state && state.updated_at) || "not seeded yet")}</code>`,
    ...(meta && meta.stateFound === false && Number(meta.releaseCount || 0) > 0
      ? ["Note: <code>draft state hidden (grant GH_TOKEN Contents: Read &amp; write)</code>"]
      : []),
    "",
  ];
  for (const cfg of feedList) {
    const fid = String(cfg.id);
    const stEntry = stateFeeds[fid] && typeof stateFeeds[fid] === "object" ? stateFeeds[fid] : null;
    const lastId = capDisplayId(stEntry && stEntry.last_id ? stEntry.last_id : "unseeded");
    const mutedTag = mutedSet.has(fid.toLowerCase()) ? " [muted]" : "";
    const errSuffix = stEntry && stEntry.last_error ? ` [err: ${escapeHtml(String(stEntry.last_error).slice(0, 36))}]` : "";
    const enLabel = cfg.enabled === false ? "off" : "on";
    lines.push(`- <b>${escapeHtml(fid)}</b> (${escapeHtml(cfg.type || "?")}, ${enLabel})${mutedTag}: <code>${escapeHtml(lastId)}</code>${errSuffix}`);
  }
  lines.push("");
  lines.push("Use /news &lt;feed&gt; or tap a feed below; use /announce to broadcast.");

  const kb = [
    [
      { text: "Check Now", callback_data: "news:run" },
      { text: "Dry Run", callback_data: "news:dry" },
      { text: "Seed State", callback_data: "news:seed" },
    ],
    [
      { text: "Refresh Directory", callback_data: "news:dir" },
      { text: "Re-Pin Directory", callback_data: "news:repin" },
    ],
  ];
  for (let i = 0; i < feedList.length; i += 3) {
    kb.push(
      feedList.slice(i, i + 3).map((cfg) => ({
        text: String(cfg.id),
        callback_data: `news:feed:${cfg.id}`,
      }))
    );
  }
  kb.push([
    { text: "Refresh", callback_data: "news:view" },
    { text: "Menu", callback_data: "menu:root" },
  ]);
  return { text: truncateLinesToLimit(lines), parse_mode: "HTML", reply_markup: { inline_keyboard: kb } };
}

export async function fetchNewsContext(env) {
  const repo = telegramRepoFromEnv(env);
  const [relPage1, cfgRes] = await Promise.all([
    ghFetch(env, `/repos/${repo}/releases?per_page=100`),
    fetchGitHubPublicFallback(env, `/repos/${repo}/contents/config/news-feeds.json`),
  ]);

  let state = { v: 1, updated_at: "", feeds: {} };
  let stateFound = false;
  let releaseCount = 0;
  if (relPage1.ok) {
    let releases = await relPage1.json();
    releaseCount = Array.isArray(releases) ? releases.length : 0;
    let found = Array.isArray(releases)
      ? releases.find((r) => r && String(r.tag_name || "").trim().toLowerCase() === NEWS_STATE_TAG)
      : null;
    for (let page = 2; !found && Array.isArray(releases) && releases.length === 100 && page <= 4; page += 1) {
      const nextRes = await ghFetch(env, `/repos/${repo}/releases?per_page=100&page=${page}`);
      if (!nextRes.ok) break;
      releases = await nextRes.json();
      found = Array.isArray(releases)
        ? releases.find((r) => r && String(r.tag_name || "").trim().toLowerCase() === NEWS_STATE_TAG)
        : null;
    }
    if (found) {
      stateFound = true;
      state = parseNewsStateFromReleases([found]);
    }
  } else {
    return { ok: false, status: relPage1.status, state: null, feeds: [], repo, stateFound: false, releaseCount: 0 };
  }

  let feeds = [];
  if (cfgRes.ok) {
    try {
      const cfgFile = await cfgRes.json();
      const rawJson = cfgFile && cfgFile.content ? decodeBase64Utf8(cfgFile.content) : "";
      const parsedCfg = rawJson ? JSON.parse(rawJson) : null;
      if (parsedCfg && Array.isArray(parsedCfg.feeds)) {
        feeds = parsedCfg.feeds;
      }
    } catch {
      feeds = [];
    }
  }

  return { ok: true, status: 200, state, feeds, repo, stateFound, releaseCount };
}

export async function renderNewsMessage(env, feedId = "") {
  const ctx = await fetchNewsContext(env);
  if (!ctx.ok) {
    return {
      text: `Failed to read news feed state (HTTP ${ctx.status}).`,
      reply_markup: { inline_keyboard: [[{ text: "Retry", callback_data: "news:view" }]] },
    };
  }
  return summarizeNewsState(ctx.state, ctx.feeds, ctx.repo, feedId, {
    stateFound: ctx.stateFound,
    releaseCount: ctx.releaseCount,
  });
}

export function parseEditCaptionCommand(rest) {
  const raw = String(rest || "").trim();
  if (!raw) {
    return { error: "Format: /editcaption <tag> [--sync | --clear | <note>] [dry]" };
  }
  const firstSpace = raw.search(/\s/);
  const tag = firstSpace === -1 ? raw : raw.slice(0, firstSpace);
  const tail = firstSpace === -1 ? "" : raw.slice(firstSpace + 1).trim();
  if (!/^[A-Za-z0-9._-]+$/.test(tag) || isProtectedInternalTag(tag)) {
    return { error: `Invalid or protected release tag '${tag}'.` };
  }
  if (!tail) {
    return {
      workflow: "channel-manager.yml",
      label: `Sync Channel Caption (${tag})`,
      inputs: {
        action: "sync-caption",
        tag,
        note: "",
        clear_note: "false",
        slot: "",
        dry_run: "false",
      },
    };
  }

  const tokens = tail.split(/\s+/).filter(Boolean);
  const explicitDry = new Set(["--dry", "--dry-run", "dry_run"]);
  const explicitSync = new Set(["--sync"]);
  const explicitClear = new Set(["--clear", "--clear-note"]);
  const bareFlagWords = new Set(["dry", "sync", "clear"]);
  const allFlagOnly = tokens.every((tok) => {
    const low = tok.toLowerCase();
    return explicitDry.has(low) || explicitSync.has(low) || explicitClear.has(low) || bareFlagWords.has(low);
  });

  let dry_run = "false";
  let clear_note = "false";
  let syncMode = false;
  const noteParts = [];
  for (const tok of tokens) {
    const low = tok.toLowerCase();
    if (explicitDry.has(low) || (allFlagOnly && low === "dry")) {
      dry_run = "true";
    } else if (explicitSync.has(low) || (allFlagOnly && low === "sync")) {
      syncMode = true;
    } else if (explicitClear.has(low) || (allFlagOnly && low === "clear")) {
      clear_note = "true";
    } else {
      noteParts.push(tok);
    }
  }
  const note = stripNewsEmojis(noteParts.join(" ")).replace(/\s+/g, " ").trim();
  const action = (syncMode || (!note && clear_note !== "true")) && !note && clear_note !== "true"
    ? "sync-caption"
    : "edit-caption";
  const label =
    action === "sync-caption"
      ? `Sync Channel Caption (${tag})${dry_run === "true" ? " (dry-run)" : ""}`
      : clear_note === "true"
        ? `Clear Caption Note (${tag})${dry_run === "true" ? " (dry-run)" : ""}`
        : `Edit Channel Caption (${tag})${dry_run === "true" ? " (dry-run)" : ""}`;
  return {
    workflow: "channel-manager.yml",
    label,
    inputs: {
      action,
      tag,
      note: clear_note === "true" ? "" : note,
      clear_note,
      slot: "",
      dry_run,
    },
  };
}

export function parsePinIndexCommand(rest) {
  const tokens = String(rest || "").trim().split(/\s+/).filter(Boolean);
  let action = "refresh-index";
  let dry_run = "false";
  for (const tok of tokens) {
    const low = tok.toLowerCase();
    if (low === "repin" || low === "--repin" || low === "pin") action = "repin-index";
    else if (low === "refresh" || low === "--refresh") action = "refresh-index";
    else if (low === "dry" || low === "--dry" || low === "dry_run") dry_run = "true";
    else return { error: `Unknown /pinindex option '${tok}'. Use repin or dry.` };
  }
  return {
    workflow: "channel-manager.yml",
    label: `${action === "repin-index" ? "Re-Pin" : "Refresh"} Channel Index${dry_run === "true" ? " (dry-run)" : ""}`,
    inputs: {
      action,
      tag: "",
      note: "",
      clear_note: "false",
      slot: "",
      dry_run,
    },
  };
}

export function parsePromoteCommand(rest) {
  const tokens = String(rest || "").trim().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) {
    return { error: "Format: /promote <tag> [dry] [nopublic] [force]" };
  }
  const tag = tokens[0];
  if (!/^[A-Za-z0-9._-]+$/.test(tag) || isProtectedInternalTag(tag)) {
    return { error: `Invalid or protected release tag '${tag}'.` };
  }
  let dry_run = "false";
  let send_public = "true";
  let force = "false";
  for (const tok of tokens.slice(1)) {
    const low = tok.toLowerCase();
    if (low === "dry" || low === "dry_run") dry_run = "true";
    else if (low === "nopublic" || low === "no-public") send_public = "false";
    else if (low === "force") force = "true";
    else return { error: `Unknown /promote option '${tok}'. Use dry, nopublic, or force.` };
  }
  return {
    workflow: "promote-release.yml",
    label: `Promote Release ${tag}${dry_run === "true" ? " (dry-run)" : ""}${force === "true" ? " (force)" : ""}`,
    inputs: { tag, send_public, dry_run, force },
  };
}

export function parsePromoteAppCommand(rest) {
  const tokens = String(rest || "").trim().split(/\s+/).filter(Boolean);
  let tag = "latest";
  let tagSet = false;
  let dry_run = "false";
  const noteParts = [];
  let inLeadingFlags = true;
  let endOfFlags = false;
  const usage = "Format: /promoteapp [tag|latest] [--dry] [note]";

  for (let i = 0; i < tokens.length; i += 1) {
    const tok = tokens[i];
    const low = tok.toLowerCase();
    const isTagToken = low === "latest" || /^v?[0-9][0-9A-Za-z._-]{0,48}$/.test(tok);

    if (!endOfFlags && tok === "--") {
      inLeadingFlags = false;
      endOfFlags = true;
      continue;
    }

    if (inLeadingFlags) {
      if (low === "--dry" || low === "--dry-run" || low === "dry" || low === "dry_run") {
        dry_run = "true";
        continue;
      }
      if (tok.startsWith("--")) {
        return { error: `Unknown /promoteapp option '${tok}'. ${usage}` };
      }
      if (!tagSet && isTagToken) {
        tag = low === "latest" ? "latest" : tok;
        tagSet = true;
        continue;
      }
      if (i === 0) {
        return { error: `Invalid KerneLab release tag '${tok}'. Use v1.0.1 or latest.` };
      }
      inLeadingFlags = false;
    }

    if (!endOfFlags && tok.startsWith("--")) {
      if (low === "--dry" || low === "--dry-run") {
        dry_run = "true";
        continue;
      }
      return { error: `Unknown /promoteapp option '${tok}'. ${usage}` };
    }

    noteParts.push(tok);
  }
  const note = stripNewsEmojis(noteParts.join(" ")).trim().slice(0, 180);
  return {
    workflow: "promote-kernelab.yml",
    label: `Promote KerneLab ${tag}${dry_run === "true" ? " (dry-run)" : ""}`,
    inputs: { tag, note, dry_run },
  };
}
