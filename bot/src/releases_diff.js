/**
 * Release listing, compatibility lookup, verification stamps, draft inspection, and release diffing.
 */

import {
  EMOJI_STRIP_RE,
  escapeHtml,
  fetchGitHubPublicFallback,
  fmtAgeShort,
  fmtMiB,
  fmtSignedInt,
  fmtSignedMiB,
  ghFetch,
  isProtectedInternalTag,
  normalizeGhRepoSlug,
  repoFromEnv,
} from "./core.js";

export const DEFAULT_SOURCE_KEY_TO_ROM = Object.freeze({
  "aospa-shadedark": "AOSPA",
  aospa: "AOSPA",
  "aospa-lkm": "AOSPA LKM",
  aospalkm: "AOSPA LKM",
  lkm: "AOSPA LKM",
  evolutionx: "Evolution X",
  "evolution-x": "Evolution X",
  evox: "Evolution X",
  pixelos: "PixelOS",
  "pixel-os": "PixelOS",
  bianca: "Bianca Project",
  "bianca-project": "Bianca Project",
  lineage: "LineageOS",
  los: "LineageOS",
  crdroid: "crDroid",
  infinityx: "InfinityX",
  lunaris: "Lunaris",
  bouquet: "Bouquet",
  melt: "Melt",
  glow: "Melt",
  custom: "Custom",
});

export const RELEASE_ROM_ORDER = [
  "AOSPA",
  "AOSPA LKM",
  "Bianca Project",
  "Evolution X",
  "PixelOS",
  "LineageOS",
  "crDroid",
  "InfinityX",
  "Lunaris",
  "Bouquet",
  "Melt",
  "Custom",
];

export function classifyReleaseRom(rel, sourceKeyToRom = DEFAULT_SOURCE_KEY_TO_ROM) {
  const sourceMap = sourceKeyToRom && typeof sourceKeyToRom === "object" ? sourceKeyToRom : DEFAULT_SOURCE_KEY_TO_ROM;
  const body = String(rel && rel.body ? rel.body : "");
  const markerMatch = body.match(/<!--\s*release-audit:\s*([\s\S]*?)\s*-->/);
  if (markerMatch) {
    try {
      const parsed = JSON.parse(markerMatch[1]);
      const entries = parsed && Array.isArray(parsed.entries) ? parsed.entries : [];
      const srcKey = String(
        (parsed && parsed.source) || (entries[0] && entries[0].source) || ""
      ).trim().toLowerCase();
      if (srcKey && sourceMap[srcKey]) return sourceMap[srcKey];
    } catch {
      // Fall through to text heuristics.
    }
  }
  const assets = (rel && Array.isArray(rel.assets) ? rel.assets : []).map((a) => a.name || "").join(" ");
  const hay = `${rel && rel.tag_name ? rel.tag_name : ""} ${rel && rel.name ? rel.name : ""} ${assets}`.toLowerCase();
  const heuristics = [
    ["AOSPA LKM", ["aospa-lkm", "kernelsu-lkm", "lkm-calcite", "lkm-beryl", "lkm-vauxite"]],
    ["Bianca Project", ["bianca", "bianca-project"]],
    ["AOSPA", ["aospa", "calcite"]],
    ["Evolution X", ["evolutionx", "evolution-x", "evox"]],
    ["PixelOS", ["pixelos", "pixel-os"]],
    ["LineageOS", ["lineage"]],
    ["crDroid", ["crdroid"]],
    ["InfinityX", ["infinityx"]],
    ["Lunaris", ["lunaris"]],
    ["Bouquet", ["bouquet"]],
    ["Melt", ["melt", "glow"]],
    ["Custom", ["custom"]],
  ];
  for (const [label, tokens] of heuristics) {
    if (tokens.some((tok) => hay.includes(tok))) return label;
  }
  return "Other";
}

function extractReleaseSha256(body, zipName) {
  const text = String(body || "");
  if (!text) return "";
  if (zipName) {
    const escaped = zipName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const shaFirst = text.match(new RegExp(`^[ \\t]*([0-9a-f]{64})[ \\t]+\\*?${escaped}[ \\t]*$`, "im"));
    if (shaFirst) return shaFirst[1].toLowerCase();
    const sections = text.split(/^###\s+/m);
    for (const sec of sections) {
      if (!new RegExp(`^\\s*\`?${escaped}\`?\\b`, "i").test(sec)) continue;
      const zipRow = sec.match(/\|\s*\*\*ZIP\s*&\s*SHA-256\*\*[^\n]*?([0-9a-f]{64})/i);
      if (zipRow) return zipRow[1].toLowerCase();
      const nonBoot = sec
        .split("\n")
        .filter((line) => !/fastboot\s+`?boot\.img`?/i.test(line))
        .join("\n");
      const secSha = nonBoot.match(/\b([0-9a-f]{64})\b/i);
      if (secSha) return secSha[1].toLowerCase();
    }
    const sameLine = text.match(new RegExp(`${escaped}[^\\n]*?\\b([0-9a-f]{64})\\b`, "i"));
    if (sameLine) return sameLine[1].toLowerCase();
    const byName = text.match(new RegExp(`${escaped}[\\s\\S]{0,1600}?\\b([0-9a-f]{64})\\b`, "i"));
    if (byName) return byName[1].toLowerCase();
  }
  const anySha = text.match(/\b([0-9a-f]{64})\b/i);
  return anySha ? anySha[1].toLowerCase() : "";
}

function encodeLatestRefreshCallback(filterLow) {
  const clean = String(filterLow || "").trim().toLowerCase().replace(/\s+/g, "-").replace(/[^a-z0-9._-]/g, "");
  if (!clean) return "latest:refresh";
  // Keep well under Telegram's 64-byte callback_data limit.
  return `latest:r:${clean.slice(0, 32)}`;
}

export function summarizeLatestReleases(releases, repo, filterQuery = "", opts = {}) {
  const sourceMap = (opts && opts.sourceKeyToRom) || DEFAULT_SOURCE_KEY_TO_ROM;
  const classifyRom = (opts && opts.classifyReleaseRom) || ((r) => classifyReleaseRom(r, sourceMap));
  const list = Array.isArray(releases) ? releases : [];
  const latestByRom = new Map();
  for (const rel of list) {
    if (!rel || rel.draft) continue;
    if (isProtectedInternalTag(rel.tag_name)) continue;
    const rom = classifyRom(rel);
    if (!latestByRom.has(rom)) latestByRom.set(rom, rel);
  }

  const filterLow = String(filterQuery || "").trim().toLowerCase();
  const mappedFilter = sourceMap[filterLow] || "";
  const orderedRoms = [
    ...RELEASE_ROM_ORDER.filter((r) => latestByRom.has(r)),
    ...[...latestByRom.keys()].filter((r) => !RELEASE_ROM_ORDER.includes(r)),
  ].filter((rom) => {
    if (!filterLow) return true;
    if (mappedFilter) return rom === mappedFilter;
    return rom.toLowerCase().includes(filterLow);
  });

  const refreshCb = encodeLatestRefreshCallback(filterLow);
  if (orderedRoms.length === 0) {
    const msg = filterLow
      ? `No public releases found for filter <code>${escapeHtml(filterLow)}</code>.`
      : "No public releases found in this repository.";
    return {
      text: msg,
      parse_mode: "HTML",
      reply_markup: {
        inline_keyboard: [
          [
            { text: "Refresh", callback_data: refreshCb },
            { text: "Menu", callback_data: "menu:root" },
          ],
        ],
      },
    };
  }

  const lines = [`<b>Latest Releases</b> (${escapeHtml(repo)})`, ""];
  for (const rom of orderedRoms) {
    const rel = latestByRom.get(rom);
    const assets = Array.isArray(rel.assets) ? rel.assets : [];
    const primaryZip =
      assets.find((a) => String(a.name || "").endsWith(".zip") && !/^restore-boot-/i.test(String(a.name || ""))) ||
      assets.find((a) => String(a.name || "").endsWith(".zip"));
    const dateStr = String(rel.published_at || rel.created_at || "").slice(0, 10) || "-";
    const title = String(rel.name || rel.tag_name || rom).trim();
    const relUrl = String(rel.html_url || `https://github.com/${repo}/releases/tag/${encodeURIComponent(rel.tag_name || "")}`);
    const sha = extractReleaseSha256(rel.body, primaryZip ? primaryZip.name : "");
    lines.push(`- <b>${escapeHtml(rom)}</b> — <a href="${escapeHtml(relUrl)}">${escapeHtml(title)}</a> (${escapeHtml(dateStr)})`);
    if (primaryZip) {
      const dlUrl = String(primaryZip.browser_download_url || relUrl);
      const shaText = sha ? ` | <code>${escapeHtml(sha.slice(0, 12))}</code>` : "";
      lines.push(`  <a href="${escapeHtml(dlUrl)}">${escapeHtml(primaryZip.name)}</a> (${escapeHtml(fmtMiB(primaryZip.size))})${shaText}`);
    }
  }

  return {
    text: lines.join("\n"),
    parse_mode: "HTML",
    reply_markup: {
      inline_keyboard: [
        [
          { text: "Refresh", callback_data: refreshCb },
          { text: "All Releases", url: `https://github.com/${repo}/releases` },
          { text: "Menu", callback_data: "menu:root" },
        ],
      ],
    },
  };
}

export async function renderLatestMessage(env, filterQuery = "", opts = {}) {
  const repo = repoFromEnv(env);
  const res = await fetchGitHubPublicFallback(env, `/repos/${repo}/releases?per_page=100`);
  if (!res.ok) {
    const hint = res.status === 403 ? "\nEnsure GH_TOKEN has Contents: Read-only." : "";
    return {
      text: `Failed to fetch releases (HTTP ${res.status}).${hint}`,
      reply_markup: {
        inline_keyboard: [[{ text: "Retry", callback_data: encodeLatestRefreshCallback(filterQuery) }]],
      },
    };
  }
  const releases = await res.json();
  return summarizeLatestReleases(releases, repo, filterQuery, opts);
}

const QUICK_RELEASE_FILTERS = [
  { label: "AOSPA", key: "aospa" },
  { label: "Melt", key: "melt" },
  { label: "Bouquet", key: "bouquet" },
  { label: "LineageOS", key: "lineage" },
  { label: "EvoX", key: "evolutionx" },
];

export function summarizeRomReleases(releases, repo, filterQuery = "", opts = {}) {
  const sourceMap = (opts && opts.sourceKeyToRom) || DEFAULT_SOURCE_KEY_TO_ROM;
  const classifyRom = (opts && opts.classifyReleaseRom) || ((r) => classifyReleaseRom(r, sourceMap));
  const list = Array.isArray(releases) ? releases : [];
  const filterLow = String(filterQuery || "").trim().toLowerCase().replace(/\s+/g, "-").replace(/[^a-z0-9._-]/g, "");
  const mappedFilter = sourceMap[filterLow] || "";

  const matched = [];
  for (const rel of list) {
    if (!rel || rel.draft) continue;
    if (isProtectedInternalTag(rel.tag_name)) continue;
    const rom = classifyRom(rel);
    if (filterLow) {
      const ok = mappedFilter ? rom === mappedFilter : rom.toLowerCase().includes(filterLow);
      if (!ok) continue;
    }
    matched.push({ rel, rom });
    if (matched.length >= 5) break;
  }

  const refreshCb = `rel:f:${filterLow.slice(0, 32)}`;
  const heading = mappedFilter
    ? `Releases — ${mappedFilter}`
    : filterLow
      ? `Releases — ${filterLow}`
      : "Recent Releases (All ROMs)";

  const keyboard = [];
  if (matched.length === 0) {
    const msg = filterLow
      ? `No public releases found for filter <code>${escapeHtml(filterLow)}</code>.`
      : "No public releases found in this repository.";
    if (filterLow) {
      keyboard.push([{ text: "All ROMs", callback_data: "rel:f:" }]);
    }
    keyboard.push([
      { text: "Refresh", callback_data: refreshCb },
      { text: "Menu", callback_data: "menu:root" },
    ]);
    return {
      text: msg,
      parse_mode: "HTML",
      reply_markup: { inline_keyboard: keyboard },
    };
  }

  const lines = [`<b>${escapeHtml(heading)}</b> (${escapeHtml(repo)})`, ""];
  const rebuildButtons = [];
  matched.forEach(({ rel, rom }, idx) => {
    const num = idx + 1;
    const assets = Array.isArray(rel.assets) ? rel.assets : [];
    const primaryZip =
      assets.find((a) => String(a.name || "").endsWith(".zip") && !/^restore-boot-/i.test(String(a.name || ""))) ||
      assets.find((a) => String(a.name || "").endsWith(".zip"));
    const dateStr = String(rel.published_at || rel.created_at || "").slice(0, 10) || "-";
    const tag = String(rel.tag_name || "").trim();
    const relUrl = String(rel.html_url || `https://github.com/${repo}/releases/tag/${encodeURIComponent(tag)}`);
    const sha = extractReleaseSha256(rel.body, primaryZip ? primaryZip.name : "");
    lines.push(`${num}. <b>${escapeHtml(rom)}</b> — <a href="${escapeHtml(relUrl)}">${escapeHtml(tag || rel.name || rom)}</a> (${escapeHtml(dateStr)})`);
    if (primaryZip) {
      const shaText = sha ? ` | <code>${escapeHtml(sha.slice(0, 12))}</code>` : "";
      lines.push(`   ${escapeHtml(primaryZip.name)} (${escapeHtml(fmtMiB(primaryZip.size))})${shaText}`);
    }
    if (rel.id !== undefined && rel.id !== null && /^\d+$/.test(String(rel.id))) {
      const shortTag = tag.length > 18 ? `${tag.slice(0, 17)}...` : (tag || `#${num}`);
      rebuildButtons.push({ text: `Rebuild #${num}: ${shortTag}`, callback_data: `rel:ask:${rel.id}` });
    }
  });

  for (let i = 0; i < rebuildButtons.length; i += 2) {
    keyboard.push(rebuildButtons.slice(i, i + 2));
  }
  const romCounts = new Map();
  for (const m of matched) {
    romCounts.set(m.rom, (romCounts.get(m.rom) || 0) + 1);
  }
  const canDiff = matched.length >= 2 && (Boolean(filterLow) || [...romCounts.values()].some((n) => n >= 2));
  if (canDiff) {
    const cleanDiffFilter = filterLow.replace(/[^a-z0-9._-]/g, "").slice(0, 32);
    keyboard.push([{ text: "Diff Latest 2", callback_data: `diff:f:${cleanDiffFilter}` }]);
  }
  if (filterLow) {
    keyboard.push([{ text: "All ROMs", callback_data: "rel:f:" }]);
  } else {
    keyboard.push(
      QUICK_RELEASE_FILTERS.slice(0, 3).map((f) => ({ text: f.label, callback_data: `rel:f:${f.key}` }))
    );
    keyboard.push(
      QUICK_RELEASE_FILTERS.slice(3).map((f) => ({ text: f.label, callback_data: `rel:f:${f.key}` }))
    );
  }
  keyboard.push([
    { text: "Refresh", callback_data: refreshCb },
    { text: "Menu", callback_data: "menu:root" },
  ]);

  return {
    text: lines.join("\n"),
    parse_mode: "HTML",
    reply_markup: { inline_keyboard: keyboard },
  };
}

export async function renderReleasesMessage(env, filterQuery = "", opts = {}) {
  const repo = repoFromEnv(env);
  const res = await fetchGitHubPublicFallback(env, `/repos/${repo}/releases?per_page=100`);
  if (!res.ok) {
    const hint = res.status === 403 ? "\nEnsure GH_TOKEN has Contents: Read-only." : "";
    return {
      text: `Failed to fetch releases (HTTP ${res.status}).${hint}`,
      reply_markup: {
        inline_keyboard: [[{ text: "Retry", callback_data: `rel:f:${String(filterQuery || "").trim().toLowerCase().replace(/\s+/g, "-").replace(/[^a-z0-9._-]/g, "").slice(0, 32)}` }]],
      },
    };
  }
  const releases = await res.json();
  return summarizeRomReleases(releases, repo, filterQuery, opts);
}

export async function renderReleaseRebuildConfirm(env, relId, opts = {}) {
  const sourceMap = (opts && opts.sourceKeyToRom) || DEFAULT_SOURCE_KEY_TO_ROM;
  const classifyRom = (opts && opts.classifyReleaseRom) || ((r) => classifyReleaseRom(r, sourceMap));
  const repo = repoFromEnv(env);
  const res = await fetchGitHubPublicFallback(env, `/repos/${repo}/releases/${encodeURIComponent(relId)}`);
  if (!res.ok) {
    return { error: `Failed to load release #${relId} (HTTP ${res.status})` };
  }
  const rel = await res.json();
  const tag = String(rel.tag_name || "").trim();
  if (!tag) return { error: `Release #${relId} has no tag_name` };
  const rom = classifyRom(rel);
  const dateStr = String(rel.published_at || rel.created_at || "").slice(0, 10) || "-";
  return {
    text: [
      `Confirm Rebuild`,
      `ROM: ${rom}`,
      `Tag: ${tag}`,
      `Published: ${dateStr}`,
      `Workflow: reproduce.yml`,
    ].join("\n"),
    reply_markup: {
      inline_keyboard: [
        [
          { text: "Confirm & Rebuild", callback_data: `rel:go:${relId}` },
          { text: "Back", callback_data: "rel:f:" },
        ],
        [{ text: "Menu", callback_data: "menu:root" }],
      ],
    },
  };
}

const DIFF_IMAGE_DELTA_WARN_BYTES = 2 * 1024 * 1024;

const DIFF_CRITICAL_TRACKED_KEYS = [
  "KSU",
  "KSU_SUSFS",
  "NOMOUNT",
  "NTSYNC",
  "LRU_GEN",
  "LRU_GEN_ENABLED",
  "SHADOW_CALL_STACK",
  "TCP_CONG_BBR",
  "WIREGUARD",
  "ZRAM",
];

const DIFF_MANAGER_SCOPED_KEYS = new Set(["KSU", "KSU_SUSFS", "NOMOUNT"]);

export function parseAuditMarker(body) {
  const text = String(body || "");
  const m = text.match(/<!--\s*release-audit:\s*([\s\S]*?)\s*-->/);
  if (!m) return null;
  try {
    const parsed = JSON.parse(m[1]);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

export function parseDiffCommand(rawText) {
  const tokens = String(rawText || "")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (tokens.length === 0) {
    return { mode: "latest", filter: "" };
  }
  if (tokens.length === 1) {
    const clean = tokens[0].trim();
    if (!/^[A-Za-z0-9._/@+-]{1,128}$/.test(clean)) {
      return { error: "Invalid filter. Usage: /diff [rom] or /diff <tag1> <tag2>" };
    }
    return { mode: "latest", filter: clean.toLowerCase() };
  }
  if (tokens.length === 2) {
    const [olderTag, newerTag] = tokens;
    const tagRe = /^[A-Za-z0-9._/@+-]{1,128}$/;
    if (!tagRe.test(olderTag) || !tagRe.test(newerTag)) {
      return { error: "Invalid release tag. Usage: /diff <tag1> <tag2>" };
    }
    return { mode: "tags", olderTag, newerTag };
  }
  return { error: "Usage: /diff [rom] or /diff <tag1> <tag2>" };
}

export function selectReleasesForDiff(releases, filterQuery = "", opts = {}) {
  const sourceMap = (opts && opts.sourceKeyToRom) || DEFAULT_SOURCE_KEY_TO_ROM;
  const classifyRom = (opts && opts.classifyReleaseRom) || ((r) => classifyReleaseRom(r, sourceMap));
  const list = Array.isArray(releases) ? releases : [];
  const pub = [];
  for (const rel of list) {
    if (!rel || rel.draft) continue;
    if (isProtectedInternalTag(rel.tag_name)) continue;
    pub.push({ rel, rom: classifyRom(rel) });
  }
  const filterLow = String(filterQuery || "").trim().toLowerCase();
  if (filterLow) {
    const mappedFilter = sourceMap[filterLow] || "";
    const matched = pub.filter(({ rom, rel }) => {
      if (mappedFilter) return rom === mappedFilter;
      return (
        rom.toLowerCase().includes(filterLow) ||
        String(rel.tag_name || "").toLowerCase().includes(filterLow)
      );
    });
    if (matched.length < 2) {
      return { error: `Need at least 2 public releases for '${filterLow}' to compare (found ${matched.length}).` };
    }
    return { older: matched[1].rel, newer: matched[0].rel, rom: matched[0].rom };
  }

  const byRom = new Map();
  for (const item of pub) {
    if (!byRom.has(item.rom)) byRom.set(item.rom, []);
    byRom.get(item.rom).push(item.rel);
  }
  for (const [rom, items] of byRom.entries()) {
    if (items.length >= 2) {
      return { older: items[1], newer: items[0], rom };
    }
  }
  if (pub.length >= 2) {
    return { older: pub[1].rel, newer: pub[0].rel, rom: `${pub[1].rom} vs ${pub[0].rom}` };
  }
  return { error: "Need at least 2 public releases in this repository to compare." };
}

export function extractBodyKernelCommit(body) {
  const m = String(body || "").match(/\|\s*\*?\*?Kernel Source\*?\*?\s*\|\s*`([^`@|]+)@[^`|]*`\s*\(`([0-9a-fA-F]{7,40})`\)/);
  if (!m) return { repo: "", commit: "" };
  return { repo: normalizeGhRepoSlug(m[1]), commit: m[2].trim() };
}

export function formatReleaseDiff(olderRel, newerRel, repo, filterKey = "", opts = {}) {
  const sourceMap = (opts && opts.sourceKeyToRom) || DEFAULT_SOURCE_KEY_TO_ROM;
  const classifyRom = (opts && opts.classifyReleaseRom) || ((r) => classifyReleaseRom(r, sourceMap));
  const oldTag = String(olderRel && olderRel.tag_name ? olderRel.tag_name : "older").trim();
  const newTag = String(newerRel && newerRel.tag_name ? newerRel.tag_name : "newer").trim();
  const oldDate = String((olderRel && (olderRel.published_at || olderRel.created_at)) || "").slice(0, 10) || "-";
  const newDate = String((newerRel && (newerRel.published_at || newerRel.created_at)) || "").slice(0, 10) || "-";
  const oldRom = classifyRom(olderRel);
  const newRom = classifyRom(newerRel);
  const romHeading = oldRom === newRom ? oldRom : `${oldRom} -> ${newRom}`;

  const oldUrl = String(
    (olderRel && olderRel.html_url) || `https://github.com/${repo}/releases/tag/${encodeURIComponent(oldTag)}`
  );
  const newUrl = String(
    (newerRel && newerRel.html_url) || `https://github.com/${repo}/releases/tag/${encodeURIComponent(newTag)}`
  );

  const oldAudit = parseAuditMarker(olderRel && olderRel.body);
  const newAudit = parseAuditMarker(newerRel && newerRel.body);

  const oldFallbackSrc = extractBodyKernelCommit(olderRel && olderRel.body);
  const newFallbackSrc = extractBodyKernelCommit(newerRel && newerRel.body);
  const kernelRepo = normalizeGhRepoSlug(
    (newAudit && newAudit.kernel_repo) ||
      (oldAudit && oldAudit.kernel_repo) ||
      newFallbackSrc.repo ||
      oldFallbackSrc.repo
  );
  const oldCommit = String((oldAudit && oldAudit.kernel_commit) || oldFallbackSrc.commit || "").trim();
  const newCommit = String((newAudit && newAudit.kernel_commit) || newFallbackSrc.commit || "").trim();

  const lines = [
    `<b>Release Diff — ${escapeHtml(romHeading)}</b>`,
    `Older: <a href="${escapeHtml(oldUrl)}">${escapeHtml(oldTag)}</a> (${escapeHtml(oldDate)})`,
    `Newer: <a href="${escapeHtml(newUrl)}">${escapeHtml(newTag)}</a> (${escapeHtml(newDate)})`,
  ];

  let compareUrl = "";
  if (oldCommit && newCommit) {
    if (
      oldCommit.toLowerCase() === newCommit.toLowerCase() ||
      newCommit.toLowerCase().startsWith(oldCommit.toLowerCase()) ||
      oldCommit.toLowerCase().startsWith(newCommit.toLowerCase())
    ) {
      lines.push(`Kernel: <code>${escapeHtml(newCommit.slice(0, 12))}</code> (unchanged)`);
    } else {
      lines.push(`Kernel: <code>${escapeHtml(oldCommit.slice(0, 12))}</code> -&gt; <code>${escapeHtml(newCommit.slice(0, 12))}</code>`);
      if (kernelRepo) {
        compareUrl = `https://github.com/${kernelRepo}/compare/${encodeURIComponent(oldCommit.slice(0, 12))}...${encodeURIComponent(newCommit.slice(0, 12))}`;
      }
    }
  }

  const oldEntries = oldAudit && Array.isArray(oldAudit.entries) ? oldAudit.entries : [];
  const newEntries = newAudit && Array.isArray(newAudit.entries) ? newAudit.entries : [];
  const oldByKey = new Map(oldEntries.filter((e) => e && typeof e === "object").map((e) => [String(e.key || ""), e]));
  const warnings = [];
  let comparedAuditRows = 0;

  if (oldEntries.length > 0 && newEntries.length > 0) {
    const ltoRank = { none: 0, thin: 1, full: 2 };
    for (const cur of newEntries) {
      if (!cur || typeof cur !== "object") continue;
      const key = String(cur.key || cur.zip_name || "kernel");
      let prev = oldByKey.get(key);
      if (!prev && oldEntries.length === 1 && newEntries.length === 1 && oldEntries[0] && typeof oldEntries[0] === "object") {
        prev = oldEntries[0];
      }
      if (!prev) continue;
      comparedAuditRows += 1;

      const curImg = Number(cur.image_size_bytes || 0);
      const prevImg = Number(prev.image_size_bytes || 0);
      const imgDelta = curImg > 0 && prevImg > 0 ? curImg - prevImg : 0;

      const findAssetZipSize = (rel, zipName) => {
        const assets = Array.isArray(rel && rel.assets) ? rel.assets : [];
        if (zipName) {
          const exact = assets.find((a) => a && a.name === zipName);
          if (exact && Number(exact.size) > 0) return Number(exact.size);
        }
        const isRestoreZip = (name) => /^restore-boot-/i.test(String(name || ""));
        const firstZip =
          assets.find((a) => a && /\.zip$/i.test(String(a.name || "")) && !isRestoreZip(a.name) && Number(a.size) > 0) ||
          assets.find((a) => a && /\.zip$/i.test(String(a.name || "")) && Number(a.size) > 0);
        return firstZip ? Number(firstZip.size) : 0;
      };
      const curZip = Number(cur.zip_size_bytes || 0) || findAssetZipSize(newerRel, cur.zip_name);
      const prevZip = Number(prev.zip_size_bytes || 0) || findAssetZipSize(olderRel, prev.zip_name);
      const zipDelta = curZip > 0 && prevZip > 0 ? curZip - prevZip : 0;

      const curMod = Number(cur.modules_count || 0);
      const prevMod = Number(prev.modules_count || 0);
      const modDelta = curMod - prevMod;

      const bits = [];
      if (curImg > 0 && prevImg > 0) {
        bits.push(`Image ${fmtMiB(prevImg)} -> ${fmtMiB(curImg)} (${fmtSignedMiB(imgDelta)})`);
        if (Math.abs(imgDelta) >= DIFF_IMAGE_DELTA_WARN_BYTES) {
          warnings.push(`${key}: Image size changed by ${fmtSignedMiB(imgDelta)}`);
        }
      } else if (curImg > 0) {
        bits.push(`Image ${fmtMiB(curImg)}`);
      }
      if (curZip > 0 && prevZip > 0) {
        bits.push(`ZIP ${fmtMiB(prevZip)} -> ${fmtMiB(curZip)} (${fmtSignedMiB(zipDelta)})`);
        if (Math.abs(zipDelta) >= DIFF_IMAGE_DELTA_WARN_BYTES) {
          warnings.push(`${key}: ZIP size changed by ${fmtSignedMiB(zipDelta)}`);
        }
      } else if (curZip > 0) {
        bits.push(`ZIP ${fmtMiB(curZip)}`);
      }
      const prevKmi = prev.kmi && typeof prev.kmi === "object" ? prev.kmi : null;
      const curKmi = cur.kmi && typeof cur.kmi === "object" ? cur.kmi : null;
      if (curKmi || prevKmi) {
        const pSt = String((prevKmi && prevKmi.status) || "").toLowerCase();
        const cSt = String((curKmi && curKmi.status) || "").toLowerCase();
        const cCh = Number((curKmi && curKmi.changed_count) || 0);
        const cRm = Number((curKmi && curKmi.removed_count) || 0);
        const kmiLabel = pSt && cSt && pSt !== cSt ? `KMI ${pSt.toUpperCase()} -> ${cSt.toUpperCase()}` : `KMI ${(cSt || pSt).toUpperCase()}`;
        bits.push(cCh || cRm ? `${kmiLabel} (${cCh} CRC / ${cRm} rm)` : kmiLabel);
        if (cSt === "mismatch") {
          warnings.push(
            pSt === "ok"
              ? `${key}: KMI ABI regressed (ok -> mismatch: ${cCh} CRC changed, ${cRm} removed)`
              : `${key}: KMI ABI mismatch (${cCh} CRC changed, ${cRm} removed)`
          );
        } else if (
          prevKmi &&
          curKmi &&
          prevKmi.digest &&
          curKmi.digest &&
          prevKmi.digest !== curKmi.digest &&
          Number(curKmi.base_symbols || 0) < Number(prevKmi.base_symbols || 0)
        ) {
          warnings.push(`${key}: Base KMI symvers digest changed (${String(prevKmi.digest).slice(0, 8)} -> ${String(curKmi.digest).slice(0, 8)})`);
        }
      }
      if (modDelta !== 0 && (curMod > 0 || prevMod > 0)) {
        bits.push(`Modules ${prevMod} -> ${curMod} (${fmtSignedInt(modDelta)})`);
        if (prevMod > 0 && modDelta < 0) {
          warnings.push(`${key}: Modules dropped (${prevMod} -> ${curMod})`);
        }
      }
      for (const [label, field] of [
        ["LTO", "lto"],
        ["CFI", "cfi"],
        ["KSU", "ksu"],
        ["SUSFS", "susfs"],
        ["NoMount", "nomount"],
        ["TCP", "tcp_cong"],
      ]) {
        const pv = String(prev[field] || "");
        const cv = String(cur[field] || "");
        if (pv !== cv && (pv || cv)) {
          bits.push(`${label} ${pv || "none"} -> ${cv || "none"}`);
        }
      }
      if (prev.cfi === "y" && cur.cfi === "n") {
        warnings.push(`${key}: CFI disabled (y -> n)`);
      }
      if (prev.lto in ltoRank && cur.lto in ltoRank && ltoRank[cur.lto] < ltoRank[prev.lto]) {
        warnings.push(`${key}: LTO downgraded (${prev.lto} -> ${cur.lto})`);
      }

      const prevTracked = prev.tracked && typeof prev.tracked === "object" ? prev.tracked : {};
      const curTracked = cur.tracked && typeof cur.tracked === "object" ? cur.tracked : {};
      const syms = [...new Set([...Object.keys(prevTracked), ...Object.keys(curTracked)])].sort();
      const cfgChanges = [];
      for (const sym of syms) {
        const ov = prevTracked[sym];
        const nv = curTracked[sym];
        if (ov === nv) continue;
        if (ov === undefined) cfgChanges.push(`+CONFIG_${sym}=${nv}`);
        else if (nv === undefined) cfgChanges.push(`-CONFIG_${sym}`);
        else cfgChanges.push(`CONFIG_${sym}:${ov}->${nv}`);
      }
      const sameTarget = String(prev.key || "") === key;
      for (const sym of DIFF_CRITICAL_TRACKED_KEYS) {
        if (!sameTarget && DIFF_MANAGER_SCOPED_KEYS.has(sym)) continue;
        const ov = prevTracked[sym];
        const nv = curTracked[sym];
        if ((ov === "y" || ov === "m") && nv !== "y" && nv !== "m") {
          warnings.push(`${key}: Feature dropped: CONFIG_${sym} (was ${ov})`);
        }
      }

      lines.push("");
      lines.push(`<b>${escapeHtml(key)}</b>`);
      if (bits.length > 0) {
        lines.push(`  ${escapeHtml(bits.join(" | "))}`);
      }
      if (cfgChanges.length > 0) {
        const shown = cfgChanges.slice(0, 6).map((c) => `<code>${escapeHtml(c)}</code>`).join(", ");
        const extra = cfgChanges.length > 6 ? ` (+${cfgChanges.length - 6} more)` : "";
        lines.push(`  Config: ${shown}${extra}`);
      } else {
        lines.push("  Config: No tracked changes");
      }
    }
  }

  // Fallback asset summary (covers LKM releases or legacy releases without audit entries)
  if (comparedAuditRows === 0) {
    const oldAssets = (Array.isArray(olderRel && olderRel.assets) ? olderRel.assets : [])
      .filter((a) => a && !String(a.name || "").endsWith(".sha256") && String(a.name || "") !== "SHA256SUMS.txt");
    const newAssets = (Array.isArray(newerRel && newerRel.assets) ? newerRel.assets : [])
      .filter((a) => a && !String(a.name || "").endsWith(".sha256") && String(a.name || "") !== "SHA256SUMS.txt");
    const oldNames = new Set(oldAssets.map((a) => String(a.name || "")));
    const newNames = new Set(newAssets.map((a) => String(a.name || "")));
    const added = newAssets.filter((a) => !oldNames.has(String(a.name || ""))).map((a) => `${a.name} (${fmtMiB(a.size)})`);
    const removed = oldAssets.filter((a) => !newNames.has(String(a.name || ""))).map((a) => String(a.name || ""));
    lines.push("");
    lines.push(`Assets: ${oldAssets.length} -&gt; ${newAssets.length}`);
    if (added.length > 0) {
      const shown = added.slice(0, 4).map((s) => escapeHtml(s)).join(", ");
      lines.push(`  Added: ${shown}${added.length > 4 ? ` (+${added.length - 4} more)` : ""}`);
    }
    if (removed.length > 0) {
      const shown = removed.slice(0, 4).map((s) => escapeHtml(s)).join(", ");
      lines.push(`  Removed: ${shown}${removed.length > 4 ? ` (+${removed.length - 4} more)` : ""}`);
    }
    if (added.length === 0 && removed.length === 0) {
      lines.push("  Same asset filenames across both releases.");
    }
  }

  if (warnings.length > 0) {
    lines.push("");
    lines.push("<b>Alerts</b>");
    for (const w of warnings.slice(0, 5)) {
      lines.push(`[WARN] ${escapeHtml(w)}`);
    }
    if (warnings.length > 5) {
      lines.push(`[WARN] (+${warnings.length - 5} more)`);
    }
  }

  let text = "";
  if (lines.join("\n").length <= 3900) {
    text = lines.join("\n");
  } else {
    const kept = [];
    let used = 0;
    for (const ln of lines) {
      const cost = ln.length + (kept.length > 0 ? 1 : 0);
      if (used + cost > 3860) break;
      kept.push(ln);
      used += cost;
    }
    kept.push("... (truncated)");
    text = kept.join("\n");
  }

  const cleanFilter = String(filterKey || "").trim().toLowerCase().replace(/[^a-z0-9._-]/g, "").slice(0, 32);
  const keyboard = [
    [
      { text: "Older Release", url: oldUrl },
      { text: "Newer Release", url: newUrl },
    ],
  ];
  if (compareUrl) {
    keyboard.push([{ text: "Compare Kernel Commits", url: compareUrl }]);
  }
  keyboard.push([
    { text: "Releases", callback_data: `rel:f:${cleanFilter}` },
    { text: "Menu", callback_data: "menu:root" },
  ]);

  return {
    text,
    parse_mode: "HTML",
    reply_markup: { inline_keyboard: keyboard },
  };
}

async function resolveDiffReleaseByTag(env, repo, tag, listCache) {
  const byTag = await fetchGitHubPublicFallback(env, `/repos/${repo}/releases/tags/${encodeURIComponent(tag)}`);
  if (byTag.ok) {
    return { ok: true, rel: await byTag.json() };
  }
  if (byTag.status === 404) {
    if (!listCache.promise) {
      listCache.promise = ghFetch(env, `/repos/${repo}/releases?per_page=50`)
        .then(async (res) => {
          if (!res.ok) return { ok: false, status: res.status, list: [] };
          const arr = await res.json().catch(() => []);
          return { ok: true, status: res.status, list: Array.isArray(arr) ? arr : [] };
        })
        .catch(() => ({ ok: false, status: 500, list: [] }));
    }
    const cached = await listCache.promise;
    if (cached.ok) {
      const hit = cached.list.find((r) => r && String(r.tag_name || "") === tag);
      if (hit) return { ok: true, rel: hit };
    }
  }
  return { ok: false, status: byTag.status };
}

export async function renderDiffMessage(env, rawArgs = "", opts = {}) {
  const parsed = parseDiffCommand(rawArgs);
  if (!parsed || parsed.error) {
    return { text: `Error: ${parsed ? parsed.error : "Invalid /diff arguments."}` };
  }
  const repo = repoFromEnv(env);
  if (parsed.mode === "tags") {
    const listCache = { promise: null };
    const [r1, r2] = await Promise.all([
      resolveDiffReleaseByTag(env, repo, parsed.olderTag, listCache),
      resolveDiffReleaseByTag(env, repo, parsed.newerTag, listCache),
    ]);
    if (!r1.ok) {
      return { text: `Release tag '${parsed.olderTag}' not found (HTTP ${r1.status}).` };
    }
    if (!r2.ok) {
      return { text: `Release tag '${parsed.newerTag}' not found (HTTP ${r2.status}).` };
    }
    return formatReleaseDiff(r1.rel, r2.rel, repo, "", opts);
  }

  const res = await fetchGitHubPublicFallback(env, `/repos/${repo}/releases?per_page=100`);
  if (!res.ok) {
    const hint = res.status === 403 ? "\nEnsure GH_TOKEN has Contents: Read-only." : "";
    return { text: `Failed to fetch releases (HTTP ${res.status}).${hint}` };
  }
  const releases = await res.json();
  const pick = selectReleasesForDiff(releases, parsed.filter, opts);
  if (pick.error) {
    return {
      text: pick.error,
      reply_markup: {
        inline_keyboard: [[{ text: "Releases", callback_data: "rel:f:" }, { text: "Menu", callback_data: "menu:root" }]],
      },
    };
  }
  return formatReleaseDiff(pick.older, pick.newer, repo, parsed.filter, opts);
}

export function parseCompatUname(raw) {
  const cleaned = String(raw || "")
    .replace(/^Linux\s+\S+\s+/i, "")
    .trim()
    .split(/\s+/)[0] || "";
  if (!cleaned) return { error: "Format: /compat <uname -r> (e.g. /compat 5.10.272-android12-calcite-ad050a7306-ma71cee43-d3c821dc3)" };
  const mVer = cleaned.match(/^(\d+\.\d+)\.(\d+)/);
  if (!mVer) return { error: `Could not parse kernel version from '${cleaned}'. Paste full uname -r output.` };
  const majorMinor = mVer[1];
  const mAospa = cleaned.match(/-(?:(android\d+)-)?(calcite|beryl|vauxite)-g?([0-9a-f]{7,12})(?:-m[0-9a-f]{6,12}-d[0-9a-f]{6,12})?/i);
  const kmiTag = mAospa && mAospa[1] ? mAospa[1].toLowerCase() : "";
  const aospaBranch = mAospa ? mAospa[2].toLowerCase() : "";
  const aospaSha = mAospa ? mAospa[3].toLowerCase() : "";
  return {
    uname: cleaned,
    majorMinor,
    kmiTag,
    aospaBranch,
    aospaSha,
    isAospa: Boolean(aospaBranch),
  };
}

export async function renderCompatMessage(env, raw) {
  const parsed = parseCompatUname(raw);
  if (parsed.error) return { text: parsed.error };
  const repo = repoFromEnv(env);
  const res = await fetchGitHubPublicFallback(env, `/repos/${repo}/releases?per_page=30`);
  if (!res.ok) return { text: `Failed to fetch releases (HTTP ${res.status}).` };
  const rawReleases = await res.json();
  const releases = (Array.isArray(rawReleases) ? rawReleases : []).filter(
    (r) => r && !r.draft && !isProtectedInternalTag(r.tag_name),
  );

  const lkmMatches = [];
  const fullMatches = [];
  for (const rel of releases) {
    const tag = String(rel.tag_name || "");
    const body = String(rel.body || "");
    const hay = `${tag} ${rel.name || ""} ${body}`.toLowerCase();
    const isLkm = hay.includes("aospa-lkm") || hay.includes("kernelsu.ko") || hay.includes("nomount.ko");
    if (isLkm) {
      if (parsed.aospaSha && hay.includes(parsed.aospaSha)) {
        lkmMatches.push({ tag, exact: true });
      } else if (parsed.aospaBranch && hay.includes(parsed.aospaBranch)) {
        lkmMatches.push({ tag, exact: false });
      }
      continue;
    }
    const verMatch = body.match(/Kernel\s+`uname`[^|]*\|\s*`(\d+\.\d+)\./i);
    if (verMatch && verMatch[1] === parsed.majorMinor) {
      if (!parsed.isAospa || hay.includes("aospa") || hay.includes(parsed.aospaBranch)) {
        fullMatches.push({ tag, rom: classifyReleaseRom(rel) });
      }
    }
  }

  const lines = [
    `<b>Kernel Compatibility Check</b>`,
    `Input: <code>${escapeHtml(parsed.uname)}</code>`,
    `Series: Linux ${escapeHtml(parsed.majorMinor)}${parsed.isAospa ? ` (AOSPA ${escapeHtml(parsed.aospaBranch)} @ ${escapeHtml(parsed.aospaSha)})` : ""}`,
    "",
  ];
  const exactLkm = lkmMatches.filter((m) => m.exact);
  if (parsed.isAospa) {
    if (exactLkm.length > 0) {
      lines.push(`Exact AOSPA LKM match: ${exactLkm.slice(0, 3).map((m) => `<code>${escapeHtml(m.tag)}</code>`).join(", ")}`);
    } else {
      lines.push("Exact AOSPA LKM vermagic match: none yet (kernel commit differs).");
    }
  }
  if (fullMatches.length > 0) {
    lines.push("Compatible full kernel releases:");
    for (const m of fullMatches.slice(0, 5)) {
      lines.push(`- ${escapeHtml(m.rom)}: <code>${escapeHtml(m.tag)}</code>`);
    }
  } else {
    lines.push(`No published Linux ${escapeHtml(parsed.majorMinor)} full kernel releases matched.`);
  }
  lines.push("", "Warning: never flash a Linux 6.6 kernel on a 5.10 ROM or vice versa.");

  const kb = [];
  if (parsed.isAospa && exactLkm.length === 0 && parsed.aospaSha) {
    let cbData = `compat:lkm:${parsed.aospaBranch}:${parsed.aospaSha}`;
    if (new TextEncoder().encode(cbData).length > 64) {
      cbData = `compat:lkm:${parsed.aospaBranch}:${parsed.aospaSha.slice(0, 12)}`;
    }
    if (new TextEncoder().encode(cbData).length <= 64) {
      kb.push([
        {
          text: `Build AOSPA LKM (${parsed.aospaBranch} @ ${parsed.aospaSha.slice(0, 8)})`,
          callback_data: cbData,
        },
      ]);
    }
  }
  kb.push([{ text: "Menu", callback_data: "menu:root" }]);
  return { text: lines.join("\n"), parse_mode: "HTML", reply_markup: { inline_keyboard: kb } };
}

const KB_VERIFIED_MARKER_RE = /<!--\s*kb-verified:\s*(\{[\s\S]*?\})\s*-->/;

const KB_VERIFIED_MARKER_GLOBAL_RE = /<!--\s*kb-verified:\s*\{[\s\S]*?\}\s*-->/g;

const KB_VERIFIED_LINE_GLOBAL_RE = /^[ \t]*>\s*\*\*Device Verified[^*\n]*:?\*\*:?[^\n]*$/gm;

export function sanitizeVerifiedNote(raw) {
  let cleaned = String(raw || "")
    .replace(EMOJI_STRIP_RE, "")
    .replace(/-->/g, "->")
    .replace(/[\r\n]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (cleaned.length > 140) {
    cleaned = cleaned.slice(0, 137).trimEnd() + "...";
  }
  return cleaned;
}

export function parseVerifiedStamp(body) {
  const m = String(body || "").match(KB_VERIFIED_MARKER_RE);
  if (!m) return null;
  try {
    const parsed = JSON.parse(m[1]);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    return {
      verified: true,
      date: String(parsed.date || "").trim().slice(0, 10),
      device: String(parsed.device || "").trim().replace(/[^A-Za-z0-9._-]+/g, "").slice(0, 32),
      note: sanitizeVerifiedNote(parsed.note || ""),
    };
  } catch {
    return null;
  }
}

export function parseVerifyCommand(rest) {
  const trimmed = String(rest || "").trim();
  if (!trimmed) {
    return {
      error: "Format: /verify <tag> [note | --clear]\nTip: paste output of kb-check.sh --brief after the tag.",
    };
  }
  const m = trimmed.match(/^(\S+)([\s\S]*)$/);
  if (!m) {
    return { error: "Format: /verify <tag> [note | --clear]" };
  }
  const tag = m[1].trim();
  const tail = String(m[2] || "").trim();
  if (!/^[A-Za-z0-9._-]+$/.test(tag)) {
    return { error: `Invalid release tag '${tag}'.` };
  }
  if (isProtectedInternalTag(tag)) {
    return { error: `Refusing to verify internal tag '${tag}'.` };
  }
  const lowTail = tail.toLowerCase();
  if (lowTail === "--clear" || lowTail === "clear") {
    return { tag, clear: true, device: "", note: "", kmiError: false };
  }

  let device = "";
  let note = "";
  let kmiError = false;
  if (/\bfeatures:\s*/i.test(tail) || /\bkb-check\s+brief\b/i.test(tail)) {
    const mDev = tail.match(/\bdevice:\s*([A-Za-z0-9._-]+)/i);
    if (mDev) device = mDev[1].trim().slice(0, 32);
    const mSel = tail.match(/\bselinux:\s*([A-Za-z0-9._/-]+)/i);
    const mFeat = tail.match(/\bfeatures:\s*([^\n]+)/i);
    const mKmi = tail.match(/\bdmesg_kmi:\s*([A-Za-z0-9/_-]+)/i);
    if (mKmi && /error/i.test(mKmi[1])) kmiError = true;
    const parts = [];
    if (mFeat) parts.push(mFeat[1].trim());
    if (mSel && mSel[1].trim().toLowerCase() !== "n/a") parts.push(`SELinux ${mSel[1].trim()}`);
    if (kmiError) parts.push("dmesg_kmi=ERROR");
    note = sanitizeVerifiedNote(parts.length ? parts.join(" | ") : tail);
  } else {
    note = sanitizeVerifiedNote(tail);
  }

  return { tag, clear: false, device, note, kmiError };
}

export function upsertVerifiedStamp(body, stamp) {
  let cleaned = String(body || "")
    .replace(KB_VERIFIED_MARKER_GLOBAL_RE, "")
    .replace(KB_VERIFIED_LINE_GLOBAL_RE, "")
    .replace(/\r\n/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trimEnd();

  if (!stamp) return cleaned;

  const date = /^\d{4}-\d{2}-\d{2}$/.test(String(stamp.date || "").trim())
    ? String(stamp.date).trim()
    : new Date().toISOString().slice(0, 10);
  const device = String(stamp.device || "marble")
    .trim()
    .replace(/[^A-Za-z0-9._-]+/g, "")
    .slice(0, 32) || "marble";
  const note = sanitizeVerifiedNote(stamp.note || "");
  const payload = { date, device, note };
  const markerLine = `<!-- kb-verified: ${JSON.stringify(payload)} -->`;
  const quoteLine = `> **Device Verified (${date}):** \`${device}\`${note ? ` — ${note}` : ""}`;
  return cleaned ? `${cleaned}\n\n${markerLine}\n${quoteLine}` : `${markerLine}\n${quoteLine}`;
}

export async function findReleaseByTagOrId(env, { tag = "", relId = "" }) {
  const repo = repoFromEnv(env);
  const permHint =
    "Ensure GH_TOKEN in Cloudflare Worker Secrets has Contents: Read & write (required to view/edit drafts & releases).";

  if (relId) {
    const res = await ghFetch(env, `/repos/${repo}/releases/${encodeURIComponent(relId)}`);
    if (!res.ok) {
      return {
        ok: false,
        status: res.status,
        error:
          res.status === 403 || res.status === 401
            ? `Failed to load release #${relId} (HTTP ${res.status}). ${permHint}`
            : `Failed to load release #${relId} (HTTP ${res.status}).`,
      };
    }
    const rel = await res.json().catch(() => null);
    if (!rel || !rel.id) return { ok: false, status: 404, error: `Release #${relId} not found.` };
    return { ok: true, rel };
  }

  let authDenied = false;
  const listRes = await ghFetch(env, `/repos/${repo}/releases?per_page=50`);
  if (listRes.ok) {
    const arr = await listRes.json().catch(() => []);
    if (Array.isArray(arr)) {
      const hit = arr.find((r) => r && String(r.tag_name || "") === tag);
      if (hit && hit.id) return { ok: true, rel: hit };
    }
  } else if (listRes.status === 403 || listRes.status === 401) {
    authDenied = true;
  }

  const byTagRes = await ghFetch(env, `/repos/${repo}/releases/tags/${encodeURIComponent(tag)}`);
  if (byTagRes.ok) {
    const rel = await byTagRes.json().catch(() => null);
    if (rel && rel.id) return { ok: true, rel };
  } else if (byTagRes.status === 403 || byTagRes.status === 401) {
    authDenied = true;
  }

  if (authDenied) {
    return { ok: false, status: 403, error: `GitHub returned HTTP 403 for '${tag}'. ${permHint}` };
  }
  return { ok: false, status: 404, error: `Release '${tag}' not found.` };
}

export async function applyReleaseVerification(env, { tag = "", relId = "", clear = false, device = "", note = "", kmiError = false }) {
  const found = await findReleaseByTagOrId(env, { tag, relId });
  if (!found.ok) return found;
  const rel = found.rel;
  const relTag = String(rel.tag_name || "").trim();
  if (!relTag || isProtectedInternalTag(relTag)) {
    return { ok: false, status: 400, error: `Refusing to modify internal tag '${relTag || relId}'.` };
  }
  const audit = parseAuditMarker(rel.body);
  const resolvedDevice =
    String(device || (audit && audit.device) || "marble")
      .trim()
      .replace(/[^A-Za-z0-9._-]+/g, "")
      .slice(0, 32) || "marble";
  const stamp = clear
    ? null
    : {
        date: new Date().toISOString().slice(0, 10),
        device: resolvedDevice,
        note: sanitizeVerifiedNote(note),
      };
  const newBody = upsertVerifiedStamp(rel.body || "", stamp);
  const repo = repoFromEnv(env);
  const patchRes = await ghFetch(env, `/repos/${repo}/releases/${encodeURIComponent(rel.id)}`, {
    method: "PATCH",
    body: JSON.stringify({ body: newBody }),
  });
  if (!patchRes.ok) {
    const hint =
      patchRes.status === 403 || patchRes.status === 401
        ? " Grant Contents: Read & write to GH_TOKEN in Cloudflare Worker Secrets to update release verification."
        : "";
    return { ok: false, status: patchRes.status, error: `Failed to update release '${relTag}' (HTTP ${patchRes.status}).${hint}` };
  }
  const updatedRel = await patchRes.json().catch(() => ({ ...rel, body: newBody }));
  return { ok: true, rel: updatedRel, stamp, clear, kmiError };
}

export function summarizeDraftReleases(releases, repo, nowMs = Date.now(), opts = {}) {
  const sourceMap = (opts && opts.sourceKeyToRom) || DEFAULT_SOURCE_KEY_TO_ROM;
  const classifyRom = (opts && opts.classifyReleaseRom) || ((r) => classifyReleaseRom(r, sourceMap));
  const pending = (Array.isArray(releases) ? releases : [])
    .filter((r) => r && (r.draft || r.prerelease) && r.tag_name && !isProtectedInternalTag(r.tag_name))
    .sort(
      (a, b) =>
        (Date.parse(b.created_at || b.published_at || "") || 0) -
        (Date.parse(a.created_at || a.published_at || "") || 0),
    );

  const lines = [`<b>Pending Draft &amp; Pre-Release Builds</b> — <code>${escapeHtml(repo)}</code>`];
  const keyboard = [];

  if (pending.length === 0) {
    lines.push("");
    lines.push("No pending draft or pre-release builds found.");
    lines.push("Note: GitHub requires Contents: Read &amp; write on GH_TOKEN to list draft releases.");
  } else {
    lines.push(`Found <b>${pending.length}</b> pending release(s):`);
    lines.push("");
    for (const rel of pending.slice(0, 6)) {
      const tag = String(rel.tag_name || "").trim();
      const kindTag = rel.draft ? "DRAFT" : "PRE";
      const rom = classifyRom(rel);
      const age = fmtAgeShort(rel.created_at || rel.published_at || "", nowMs);
      const primaryZip = (Array.isArray(rel.assets) ? rel.assets : []).find(
        (a) => a && /\.zip$/i.test(String(a.name || "")) && !/^restore-boot-/i.test(String(a.name || "")),
      );
      const sizeStr = primaryZip ? fmtMiB(primaryZip.size) : "no ZIP";
      const bodyStr = String(rel.body || "");
      const verified = parseVerifiedStamp(bodyStr);
      const verLabel = verified ? "Verified" : "Unverified";
      const qgHeld =
        /pre-publish quality gate\s*\(blocked/i.test(bodyStr) ||
        (/quality\s+gate/i.test(bodyStr) && /\b(?:blocked|held|fail:)\b/i.test(bodyStr));
      const relUrl = rel.html_url || `https://github.com/${repo}/releases/tag/${encodeURIComponent(tag)}`;
      lines.push(
        `- [${kindTag}] <a href="${escapeHtml(relUrl)}">${escapeHtml(tag)}</a> (${escapeHtml(rom)}, ${escapeHtml(sizeStr)}, ${escapeHtml(age)}, ${verLabel}${qgHeld ? ", QG: HELD" : ""})`,
      );

      if (rel.id && keyboard.length < 5) {
        const shortTag = tag.length > 16 ? `${tag.slice(0, 14)}..` : tag;
        const row = [{ text: `Promote ${shortTag}`, callback_data: `draft:pask:${rel.id}` }];
        if (!verified) {
          row.push({ text: "Verify", callback_data: `draft:vgo:${rel.id}` });
        }
        if (rel.draft === true) {
          row.push({ text: "Delete", callback_data: `draft:dask:${rel.id}` });
        }
        keyboard.push(row);
      }
    }
    if (pending.length > 6) {
      lines.push(`... (+${pending.length - 6} more pending release(s))`);
    }
  }

  keyboard.push([
    { text: "Refresh", callback_data: "draft:list" },
    { text: "Menu", callback_data: "menu:root" },
  ]);

  return {
    text: lines.join("\n"),
    parse_mode: "HTML",
    reply_markup: { inline_keyboard: keyboard },
  };
}

export async function renderDraftsMessage(env, opts = {}) {
  const repo = repoFromEnv(env);
  const res = await ghFetch(env, `/repos/${repo}/releases?per_page=30`);
  if (!res.ok) {
    const hint =
      res.status === 403 || res.status === 401
        ? "\nEnsure GH_TOKEN in Cloudflare Worker Secrets has Contents: Read & write (required by GitHub to list and manage draft releases)."
        : "";
    return {
      text: `Failed to fetch draft releases (HTTP ${res.status}).${hint}`,
      reply_markup: {
        inline_keyboard: [[{ text: "Retry", callback_data: "draft:list" }, { text: "Menu", callback_data: "menu:root" }]],
      },
    };
  }
  const releases = await res.json().catch(() => []);
  return summarizeDraftReleases(releases, repo, Date.now(), opts);
}

export function createReleasesDiff({ sourceKeyToRom } = {}) {
  const sourceMap = Object.freeze({
    ...DEFAULT_SOURCE_KEY_TO_ROM,
    ...(sourceKeyToRom && typeof sourceKeyToRom === "object" ? sourceKeyToRom : {}),
  });
  const classifyRom = (rel) => classifyReleaseRom(rel, sourceMap);
  const opts = { sourceKeyToRom: sourceMap, classifyReleaseRom: classifyRom };
  return {
    sourceKeyToRom: sourceMap,
    classifyReleaseRom: classifyRom,
    summarizeLatestReleases: (releases, repo, filterQuery = "") =>
      summarizeLatestReleases(releases, repo, filterQuery, opts),
    renderLatestMessage: (env, filterQuery = "") => renderLatestMessage(env, filterQuery, opts),
    summarizeRomReleases: (releases, repo, filterQuery = "") =>
      summarizeRomReleases(releases, repo, filterQuery, opts),
    renderReleasesMessage: (env, filterQuery = "") => renderReleasesMessage(env, filterQuery, opts),
    renderReleaseRebuildConfirm: (env, relId) => renderReleaseRebuildConfirm(env, relId, opts),
    selectReleasesForDiff: (releases, filterQuery = "") => selectReleasesForDiff(releases, filterQuery, opts),
    formatReleaseDiff: (olderRel, newerRel, repo, filterKey = "") =>
      formatReleaseDiff(olderRel, newerRel, repo, filterKey, opts),
    renderDiffMessage: (env, rawArgs = "") => renderDiffMessage(env, rawArgs, opts),
    summarizeDraftReleases: (releases, repo, nowMs = Date.now()) =>
      summarizeDraftReleases(releases, repo, nowMs, opts),
    renderDraftsMessage: (env) => renderDraftsMessage(env, opts),
    parseAuditMarker,
    parseDiffCommand,
    extractBodyKernelCommit,
    parseCompatUname,
    renderCompatMessage,
    sanitizeVerifiedNote,
    parseVerifiedStamp,
    parseVerifyCommand,
    upsertVerifiedStamp,
    findReleaseByTagOrId,
    applyReleaseVerification,
  };
}
