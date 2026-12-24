/**
 * Upstream kernel changelog inspection and commit risk assessment helpers.
 */

import {
  USER_AGENT,
  escapeHtml,
  fetchGitHubPublicFallback,
  isProtectedInternalTag,
  refFromEnv,
  repoFromEnv,
  utf8ByteLen,
} from "./core.js";
import {
  DEFAULT_SOURCE_KEY_TO_ROM,
  classifyReleaseRom,
  extractBodyKernelCommit,
  parseAuditMarker,
  parseCompatUname,
} from "./releases_diff.js";

const DEFAULT_CHANGELOG_CATALOG = Object.freeze({
  aospSources: Object.freeze(["evolutionx", "pixelos", "bianca", "lineage", "crdroid", "infinityx", "lunaris"]),
  lkmBranches: Object.freeze(["calcite", "beryl", "vauxite"]),
  preflightAllowedSources: new Set(["aospa-shadedark"]),
  defaultState: (kind = "a") => ({ kind, src: 0, m: 15, s: "l", nm: "d", d: 1, l: "f", sc: "i", h: 0, dr: 0, tw: 0, k: 0 }),
  encodeState: () => "",
  sourceKeyToRom: DEFAULT_SOURCE_KEY_TO_ROM,
  classifyReleaseRom: (rel) => classifyReleaseRom(rel, DEFAULT_SOURCE_KEY_TO_ROM),
});

function resolveCatalogOpts(opts) {
  if (!opts || typeof opts !== "object") return DEFAULT_CHANGELOG_CATALOG;
  const sourceMap = Object.freeze({
    ...DEFAULT_SOURCE_KEY_TO_ROM,
    ...(opts.sourceKeyToRom && typeof opts.sourceKeyToRom === "object" ? opts.sourceKeyToRom : {}),
  });
  return {
    aospSources: Array.isArray(opts.aospSources) ? opts.aospSources : DEFAULT_CHANGELOG_CATALOG.aospSources,
    lkmBranches: Array.isArray(opts.lkmBranches) ? opts.lkmBranches : DEFAULT_CHANGELOG_CATALOG.lkmBranches,
    preflightAllowedSources:
      opts.preflightAllowedSources instanceof Set
        ? opts.preflightAllowedSources
        : Array.isArray(opts.preflightAllowedSources)
          ? new Set(opts.preflightAllowedSources)
          : DEFAULT_CHANGELOG_CATALOG.preflightAllowedSources,
    defaultState: typeof opts.defaultState === "function" ? opts.defaultState : DEFAULT_CHANGELOG_CATALOG.defaultState,
    encodeState: typeof opts.encodeState === "function" ? opts.encodeState : DEFAULT_CHANGELOG_CATALOG.encodeState,
    sourceKeyToRom: sourceMap,
    classifyReleaseRom:
      typeof opts.classifyReleaseRom === "function"
        ? opts.classifyReleaseRom
        : (rel) => classifyReleaseRom(rel, sourceMap),
  };
}

export const UPSTREAM_HIGH_RISK_PREFIXES = [
  "fs/namespace.c",
  "fs/stat.c",
  "fs/namei.c",
  "fs/open.c",
  "fs/readdir.c",
  "fs/proc/",
  "fs/overlayfs/",
  "fs/devpts/",
  "kernel/reboot.c",
  "kernel/sys.c",
  "scripts/kallsyms.c",
  "scripts/mod/modpost.c",
  "security/selinux/",
  "drivers/kernelsu",
  "build.sh",
  "arch/arm64/configs/",
];

export const UPSTREAM_MEDIUM_RISK_PREFIXES = [
  "mm/",
  "net/ipv4/tcp",
  "include/linux/fs.h",
  "include/linux/mount.h",
  "include/linux/sched.h",
  "drivers/android/",
  "android/abi_gki_",
];

export function matchUpstreamRiskPrefix(path, prefixes) {
  const clean = String(path || "").trim().replace(/^[./]+/, "");
  if (!clean) return false;
  for (const pref of prefixes) {
    if (pref.endsWith("/")) {
      if (clean.startsWith(pref)) return true;
    } else if (clean === pref || clean.startsWith(pref)) {
      return true;
    }
  }
  return false;
}

export function assessUpstreamChangedFiles(files) {
  if (!Array.isArray(files) || files.length === 0) {
    return {
      risk: "UNKNOWN",
      highFiles: [],
      mediumFiles: [],
      totalFiles: 0,
      summary: "no file list available",
    };
  }
  const highFiles = [];
  const mediumFiles = [];
  const seenHigh = new Set();
  const seenMed = new Set();
  let totalFiles = 0;

  for (const raw of files) {
    const clean = String(raw || "").trim().replace(/^[./]+/, "");
    if (!clean) continue;
    totalFiles += 1;
    if (matchUpstreamRiskPrefix(clean, UPSTREAM_HIGH_RISK_PREFIXES)) {
      if (!seenHigh.has(clean)) {
        seenHigh.add(clean);
        highFiles.push(clean);
      }
    } else if (matchUpstreamRiskPrefix(clean, UPSTREAM_MEDIUM_RISK_PREFIXES)) {
      if (!seenMed.has(clean)) {
        seenMed.add(clean);
        mediumFiles.push(clean);
      }
    }
  }

  if (totalFiles === 0) {
    return {
      risk: "UNKNOWN",
      highFiles: [],
      mediumFiles: [],
      totalFiles: 0,
      summary: "no file list available",
    };
  }
  if (highFiles.length > 0) {
    const preview = highFiles.slice(0, 3).join(", ");
    const extra = highFiles.length > 3 ? ` (+${highFiles.length - 3})` : "";
    return {
      risk: "HIGH",
      highFiles,
      mediumFiles,
      totalFiles,
      summary: `sensitive files touched: ${preview}${extra}`,
    };
  }
  if (mediumFiles.length > 0) {
    const preview = mediumFiles.slice(0, 3).join(", ");
    const extra = mediumFiles.length > 3 ? ` (+${mediumFiles.length - 3})` : "";
    return {
      risk: "MEDIUM",
      highFiles: [],
      mediumFiles,
      totalFiles,
      summary: `core mm/net/ABI headers: ${preview}${extra}`,
    };
  }
  return {
    risk: "LOW",
    highFiles: [],
    mediumFiles: [],
    totalFiles,
    summary: `${totalFiles} driver/board file(s), no sensitive hook paths`,
  };
}

export const FALLBACK_UPSTREAM_SOURCES = {
  "aospa-shadedark": {
    display: "AOSPA",
    repo: "aospa-shadedark/android_kernel_xiaomi_sm8450",
    ref: "calcite",
  },
  evolutionx: {
    display: "Evolution X",
    repo: "Evolution-X-Devices/kernel_xiaomi_sm8450",
    ref: "cnb-6.6",
  },
  pixelos: {
    display: "PixelOS",
    repo: "tgiraud2007/android_kernel_xiaomi_sm8450-6.6",
    ref: "seventeen",
  },
  bianca: {
    display: "Bianca Project",
    repo: "nekoshirro/platform_kernel_xiaomi_marble",
    ref: "17-6.6",
  },
  lineage: {
    display: "LineageOS",
    repo: "LineageOS/android_kernel_xiaomi_sm8450",
    ref: "lineage-24.0",
  },
  crdroid: {
    display: "crDroid",
    repo: "crdroidandroid/android_kernel_xiaomi_sm8450",
    ref: "17.0",
  },
  infinityx: {
    display: "InfinityX",
    repo: "aosp-pablo/android_kernel_xiaomi_sm8450",
    ref: "17",
  },
  lunaris: {
    display: "Lunaris",
    repo: "dhanush281/android_kernel_xiaomi_sm8450",
    ref: "5.10.276",
  },
  melt: {
    display: "Melt",
    repo: "Pzqqt/android_kernel_xiaomi_marble",
    ref: "melt-rebase-4LazyGoogle",
  },
  bouquet: {
    display: "Bouquet",
    repo: "Pzqqt/android_kernel_xiaomi_marble",
    ref: "bouquet_ci",
  },
};

export async function loadLiveSourcesConfig(env) {
  const merged = {};
  for (const [k, v] of Object.entries(FALLBACK_UPSTREAM_SOURCES)) {
    merged[k] = { ...v };
  }
  try {
    const repo = repoFromEnv(env);
    const ref = refFromEnv(env);
    const rawUrl = `https://raw.githubusercontent.com/${repo}/${encodeURIComponent(ref)}/config/sources.json`;
    const res = await fetch(rawUrl, { headers: { "User-Agent": USER_AGENT } });
    if (res && res.ok) {
      const cfg = await res.json().catch(() => null);
      if (cfg && typeof cfg === "object") {
        for (const [k, v] of Object.entries(cfg)) {
          if (!v || typeof v !== "object") continue;
          if (v.fetch === "git" && v.repo && v.ref) {
            merged[k] = {
              display: String(v.display || (merged[k] && merged[k].display) || k),
              repo: String(v.repo).trim(),
              ref: String(v.ref).trim(),
            };
          }
        }
      }
    }
  } catch {
    // Non-fatal; keep fallback table.
  }
  return merged;
}

export function parseChangelogTarget(rawText, sourcesMap = null, opts = {}) {
  const cat = resolveCatalogOpts(opts);
  const tokens = String(rawText || "").trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return { picker: true };

  const table = sourcesMap && typeof sourcesMap === "object" ? sourcesMap : FALLBACK_UPSTREAM_SOURCES;
  const rawFirst = tokens[0];
  const rawSecond = tokens[1] || "";

  let lkmBranch = "";
  if (rawFirst === "lkm" || rawFirst === "aospa-lkm") {
    const cand = rawSecond || "calcite";
    if (!cat.lkmBranches.includes(cand)) {
      return { error: `Unknown AOSPA LKM branch '${cand}'. Use: ${cat.lkmBranches.join(", ")}.` };
    }
    lkmBranch = cand;
  } else if (rawFirst.startsWith("lkm-")) {
    const cand = rawFirst.slice(4);
    if (!cat.lkmBranches.includes(cand)) {
      return { error: `Unknown AOSPA LKM branch '${cand}'. Use: ${cat.lkmBranches.join(", ")}.` };
    }
    lkmBranch = cand;
  }

  if (lkmBranch) {
    const baseAospa = table["aospa-shadedark"] || FALLBACK_UPSTREAM_SOURCES["aospa-shadedark"];
    const brIdx = Math.max(0, cat.lkmBranches.indexOf(lkmBranch));
    return {
      key: `lkm-${lkmBranch}`,
      label: `AOSPA LKM (${lkmBranch})`,
      upstreamRepo: baseAospa.repo,
      upstreamRef: lkmBranch,
      releaseMatchKey: "aospa-lkm",
      preflightSource: "aospa-shadedark",
      buildState: { ...cat.defaultState("l"), br: brIdx },
      lkmBranch,
    };
  }

  const aliasMap = {
    aospa: "aospa-shadedark",
    "aospa-shadedark": "aospa-shadedark",
    evox: "evolutionx",
    "evolution-x": "evolutionx",
    evolutionx: "evolutionx",
    pixel: "pixelos",
    "pixel-os": "pixelos",
    pixelos: "pixelos",
    bianca: "bianca",
    "bianca-project": "bianca",
    biancaproject: "bianca",
    los: "lineage",
    lineage: "lineage",
    lineageos: "lineage",
    crdroid: "crdroid",
    infinity: "infinityx",
    infinityx: "infinityx",
    lunaris: "lunaris",
    melt: "melt",
    glow: "melt",
    bouquet: "bouquet",
  };
  const canonical = aliasMap[rawFirst];
  if (!canonical || !table[canonical]) {
    return {
      error: `Unknown ROM '${rawFirst}'. Use: aospa, lkm [calcite|beryl|vauxite], evolutionx, pixelos, bianca, lineage, crdroid, infinityx, lunaris, melt, bouquet.`,
    };
  }

  const meta = table[canonical];
  if (canonical === "aospa-shadedark") {
    return {
      key: "aospa",
      label: "AOSPA",
      upstreamRepo: meta.repo,
      upstreamRef: meta.ref,
      releaseMatchKey: "aospa-shadedark",
      preflightSource: "aospa-shadedark",
      buildState: cat.defaultState("p"),
      lkmBranch: "",
    };
  }
  if (canonical === "melt" || canonical === "bouquet") {
    return {
      key: canonical,
      label: meta.display,
      upstreamRepo: meta.repo,
      upstreamRef: meta.ref,
      releaseMatchKey: canonical,
      preflightSource: "",
      buildState: { ...cat.defaultState("z"), v: canonical === "melt" ? "m" : "b" },
      lkmBranch: "",
    };
  }

  const aospIdx = Math.max(0, cat.aospSources.indexOf(canonical));
  return {
    key: canonical,
    label: meta.display || canonical,
    upstreamRepo: meta.repo,
    upstreamRef: meta.ref,
    releaseMatchKey: canonical,
    preflightSource: cat.preflightAllowedSources.has(canonical) ? canonical : "",
    buildState: { ...cat.defaultState("a"), src: aospIdx },
    lkmBranch: "",
  };
}

export function extractBaselineFromReleases(releases, target, opts = {}) {
  const cat = resolveCatalogOpts(opts);
  const list = (Array.isArray(releases) ? releases : []).filter(
    (r) => r && r.tag_name && !isProtectedInternalTag(r.tag_name),
  );
  const expectedRom = cat.sourceKeyToRom[target.releaseMatchKey] || "";
  const matches = list.filter((r) => {
    const rom = cat.classifyReleaseRom(r);
    if (expectedRom && rom.toLowerCase() !== expectedRom.toLowerCase()) return false;
    if (target.lkmBranch) {
      const hay = `${r.tag_name || ""} ${r.name || ""} ${r.body || ""}`.toLowerCase();
      if (!hay.includes(target.lkmBranch)) return false;
    }
    return true;
  });

  if (matches.length === 0) return null;
  const rel = matches.find((r) => !r.draft) || matches[0];
  const body = String(rel.body || "");
  const audit = parseAuditMarker(body);

  let sha = "";
  const candidates = [
    audit && audit.kernel_commit ? String(audit.kernel_commit).trim() : "",
    extractBodyKernelCommit(body).commit,
  ];
  if (target.key === "aospa" || target.lkmBranch) {
    const mUname =
      body.match(/\*?\*?Kernel\s+`uname`\*?\*?\s*\|\s*`([^`]+)`/i) ||
      body.match(/^\s*-\s*\*?\*?Vermagic:?\*?\*?\s*`([^`]+)`/im);
    if (mUname) {
      const compat = parseCompatUname(mUname[1]);
      if (compat && compat.aospaSha) candidates.push(compat.aospaSha);
    }
  }
  for (const cand of candidates) {
    if (cand && /^[0-9a-fA-F]{7,40}$/.test(cand)) {
      sha = cand.toLowerCase();
      break;
    }
  }
  return {
    tag: String(rel.tag_name || "").trim(),
    date: String(rel.published_at || rel.created_at || "").slice(0, 10) || "n/a",
    sha,
    isDraft: Boolean(rel.draft),
  };
}

export function renderChangelogPicker() {
  return {
    text: "Select a ROM kernel tree to check live upstream commits and risk level:",
    reply_markup: {
      inline_keyboard: [
        [
          { text: "AOSPA", callback_data: "cl:v:aospa" },
          { text: "AOSPA LKM", callback_data: "cl:v:lkm-calcite" },
          { text: "Evolution X", callback_data: "cl:v:evolutionx" },
        ],
        [
          { text: "PixelOS", callback_data: "cl:v:pixelos" },
          { text: "LineageOS", callback_data: "cl:v:lineage" },
          { text: "crDroid", callback_data: "cl:v:crdroid" },
        ],
        [
          { text: "InfinityX", callback_data: "cl:v:infinityx" },
          { text: "Lunaris", callback_data: "cl:v:lunaris" },
          { text: "Bianca", callback_data: "cl:v:bianca" },
        ],
        [
          { text: "Melt", callback_data: "cl:v:melt" },
          { text: "Bouquet", callback_data: "cl:v:bouquet" },
          { text: "Menu", callback_data: "menu:root" },
        ],
      ],
    },
  };
}

export function shaMatchesPrefix(a, b) {
  const sa = String(a || "").trim().toLowerCase();
  const sb = String(b || "").trim().toLowerCase();
  if (!sa || !sb || sa.length < 7 || sb.length < 7) return false;
  return sa === sb || sa.startsWith(sb) || sb.startsWith(sa);
}

export function formatUpstreamChangelog(target, baseline, compareData, fallbackCommits = [], headCommitPayload = null, errorMsg = "", opts = {}) {
  const cat = resolveCatalogOpts(opts);
  const treeUrl = `https://github.com/${target.upstreamRepo}/commits/${encodeURIComponent(target.upstreamRef)}`;
  const lines = [
    `<b>Upstream Changelog — ${escapeHtml(target.label)}</b>`,
    `Tree: <code>${escapeHtml(target.upstreamRepo)}@${escapeHtml(target.upstreamRef)}</code>`,
  ];
  if (baseline) {
    lines.push(
      `Last release: <code>${escapeHtml(baseline.tag)}</code> (${escapeHtml(baseline.date)}${baseline.sha ? ` · ${escapeHtml(baseline.sha.slice(0, 10))}` : ""})`,
    );
  } else {
    lines.push("Last release: none published yet");
  }
  lines.push("");

  let headSha = "";
  let riskLevel = "UNKNOWN";
  let compareUrl = treeUrl;

  if (errorMsg) {
    lines.push(`Failed to fetch upstream commits: ${escapeHtml(errorMsg)}`);
  } else if (compareData && (compareData.status === "identical" || Number(compareData.ahead_by || 0) === 0) && compareData.status !== "diverged") {
    headSha = baseline && baseline.sha ? baseline.sha : "";
    riskLevel = "NONE";
    lines.push(`Up to date! No new upstream commits since <code>${escapeHtml(baseline ? baseline.tag : target.upstreamRef)}</code>.`);
    lines.push("Risk: <code>NONE</code>");
  } else if (compareData && Array.isArray(compareData.commits) && compareData.commits.length > 0 && compareData.status !== "diverged") {
    const isMany = compareData.status === "many";
    const rawCommits = compareData.commits;
    const newestFirst = [...rawCommits].reverse();
    headSha = String(newestFirst[0].sha || "").trim();
    const totalAhead = isMany ? "10+" : Math.max(Number(compareData.ahead_by || 0), rawCommits.length);
    const filesList = Array.isArray(compareData.files)
      ? compareData.files.map((f) => (f && f.filename ? f.filename : "")).filter(Boolean)
      : [];
    const riskRep = assessUpstreamChangedFiles(filesList);
    riskLevel = riskRep.risk;
    compareUrl = String(compareData.html_url || compareUrl);

    if (isMany) {
      lines.push(`New commits: <b>10+</b> (or rebased) | Recent Risk: <code>${escapeHtml(riskRep.risk)}</code> (${escapeHtml(riskRep.summary)})`);
    } else {
      lines.push(`New commits: <b>${totalAhead}</b> | Risk: <code>${escapeHtml(riskRep.risk)}</code> (${escapeHtml(riskRep.summary)})`);
    }
    lines.push("");
    for (const item of newestFirst.slice(0, 10)) {
      const sha7 = String(item.sha || "").slice(0, 7);
      const cObj = (item && item.commit) || {};
      const subj = String(cObj.message || "").split(/\r?\n/)[0].trim().slice(0, 68);
      const dt = String(((cObj.committer || cObj.author || {}).date) || "").slice(0, 10);
      lines.push(`- <code>${escapeHtml(sha7)}</code> ${escapeHtml(subj)}${dt ? ` (${escapeHtml(dt)})` : ""}`);
    }
    if (isMany) {
      lines.push("... (compare truncated for speed — tap Compare on GitHub for full diff)");
    } else if (typeof totalAhead === "number" && totalAhead > 10) {
      lines.push(`... (+${totalAhead - 10} older commit(s))`);
    }
  } else if (Array.isArray(fallbackCommits) && fallbackCommits.length > 0) {
    headSha = String((fallbackCommits[0] && fallbackCommits[0].sha) || "").trim();
    const headFiles =
      headCommitPayload && Array.isArray(headCommitPayload.files)
        ? headCommitPayload.files.map((f) => (f && f.filename ? f.filename : "")).filter(Boolean)
        : [];
    const riskRep = assessUpstreamChangedFiles(headFiles);
    riskLevel = riskRep.risk;
    const reason =
      compareData && compareData.status === "diverged"
        ? `Baseline <code>${escapeHtml(baseline ? baseline.sha.slice(0, 10) : "")}</code> diverged (tree rebased)`
        : baseline && baseline.sha
          ? `Compare unavailable for <code>${escapeHtml(baseline.sha.slice(0, 10))}</code> (rebased/squashed)`
          : "No baseline commit recorded";
    lines.push(`${reason} — latest commits on <code>${escapeHtml(target.upstreamRef)}</code>:`);
    if (riskRep.risk !== "UNKNOWN") {
      lines.push(`HEAD Risk: <code>${escapeHtml(riskRep.risk)}</code> (${escapeHtml(riskRep.summary)})`);
    }
    lines.push("");
    for (const item of fallbackCommits.slice(0, 8)) {
      const sha7 = String(item.sha || "").slice(0, 7);
      const cObj = (item && item.commit) || {};
      const subj = String(cObj.message || "").split(/\r?\n/)[0].trim().slice(0, 68);
      const dt = String(((cObj.committer || cObj.author || {}).date) || "").slice(0, 10);
      lines.push(`- <code>${escapeHtml(sha7)}</code> ${escapeHtml(subj)}${dt ? ` (${escapeHtml(dt)})` : ""}`);
    }
  } else {
    lines.push("No upstream commits returned for this branch.");
  }

  const keyboard = [];
  const encodedState = String(cat.encodeState(target.buildState) || "") || "menu:root";
  const row1 = [{ text: `Build Now (${target.label})`, callback_data: encodedState }];
  if (target.lkmBranch && /^[0-9a-f]{7,40}$/i.test(headSha)) {
    const lkmCb = `compat:lkm:${target.lkmBranch}:${headSha.slice(0, 12)}`;
    if (utf8ByteLen(lkmCb) <= 64) {
      row1.push({ text: `Build LKM @ ${headSha.slice(0, 8)}`, callback_data: lkmCb });
    }
  }
  keyboard.push(row1);

  if (riskLevel === "HIGH" && target.preflightSource && cat.preflightAllowedSources.has(target.preflightSource)) {
    keyboard.push([{ text: "Pre-Flight Guard", callback_data: `cl:pf:${target.preflightSource}` }]);
  }

  keyboard.push([
    { text: compareData && compareData.html_url ? "Compare on GitHub" : "Upstream Commits", url: compareUrl },
    { text: "Refresh", callback_data: `cl:v:${target.key}` },
    { text: "Other ROM", callback_data: "cl:menu" },
  ]);

  return {
    text: lines.join("\n"),
    parse_mode: "HTML",
    reply_markup: { inline_keyboard: keyboard },
  };
}

export async function fetchRecentCommitFilenames(env, upstreamRepo, commits, maxCount = 3) {
  const picked = (Array.isArray(commits) ? commits : []).slice(0, maxCount).filter((c) => c && c.sha);
  const payloads = await Promise.all(
    picked.map((c) =>
      fetchGitHubPublicFallback(env, `/repos/${upstreamRepo}/commits/${encodeURIComponent(c.sha)}`)
        .then((res) => (res && res.ok ? res.json().catch(() => null) : null))
        .catch(() => null),
    ),
  );
  const files = [];
  const seen = new Set();
  for (const p of payloads) {
    if (!p || !Array.isArray(p.files)) continue;
    for (const f of p.files) {
      const name = f && f.filename ? String(f.filename).trim() : "";
      if (name && !seen.has(name)) {
        seen.add(name);
        files.push(name);
      }
    }
  }
  return files;
}

export async function renderChangelogMessage(env, rawArgs = "", opts = {}) {
  const sourcesMap = await loadLiveSourcesConfig(env);
  const parsed = parseChangelogTarget(rawArgs, sourcesMap, opts);
  if (parsed.picker) return renderChangelogPicker();
  if (parsed.error) return { text: parsed.error, reply_markup: renderChangelogPicker().reply_markup };

  const repo = repoFromEnv(env);
  let releases = [];
  let commits = [];
  let errorMsg = "";

  const [relRes, commitsRes] = await Promise.all([
    fetchGitHubPublicFallback(env, `/repos/${repo}/releases?per_page=30`).catch(() => null),
    fetchGitHubPublicFallback(
      env,
      `/repos/${parsed.upstreamRepo}/commits?sha=${encodeURIComponent(parsed.upstreamRef)}&per_page=10`,
    ).catch(() => null),
  ]);

  if (relRes && relRes.ok) {
    const relData = await relRes.json().catch(() => []);
    if (Array.isArray(relData)) releases = relData;
  }

  if (!commitsRes || !commitsRes.ok) {
    errorMsg = `GitHub commits HTTP ${commitsRes ? commitsRes.status : "network error"}`;
    return formatUpstreamChangelog(parsed, extractBaselineFromReleases(releases, parsed, opts), null, [], null, errorMsg, opts);
  }
  const cData = await commitsRes.json().catch(() => []);
  if (Array.isArray(cData)) commits = cData;

  const baseline = extractBaselineFromReleases(releases, parsed, opts);
  if (commits.length === 0) {
    return formatUpstreamChangelog(parsed, baseline, null, [], null, "", opts);
  }

  const headCommit = commits[0];
  const headSha = String(headCommit.sha || "").trim();

  if (!baseline || !baseline.sha) {
    const hRes = headSha
      ? await fetchGitHubPublicFallback(env, `/repos/${parsed.upstreamRepo}/commits/${encodeURIComponent(headSha)}`).catch(() => null)
      : null;
    const headCommitPayload = hRes && hRes.ok ? await hRes.json().catch(() => null) : null;
    return formatUpstreamChangelog(parsed, baseline, null, commits, headCommitPayload, "", opts);
  }

  if (shaMatchesPrefix(headSha, baseline.sha)) {
    return formatUpstreamChangelog(parsed, baseline, { status: "identical", ahead_by: 0, commits: [], files: [] }, [], null, "", opts);
  }

  const baseIdx = commits.findIndex((c) => c && shaMatchesPrefix(c.sha, baseline.sha));
  if (baseIdx >= 1) {
    // Baseline is within the newest 10 commits: safe to call lightweight /compare for exact changed files.
    const spec = `${encodeURIComponent(baseline.sha)}...${encodeURIComponent(parsed.upstreamRef)}`;
    const cmpRes = await fetchGitHubPublicFallback(env, `/repos/${parsed.upstreamRepo}/compare/${spec}`).catch(() => null);
    if (cmpRes && cmpRes.ok) {
      const cmpJson = await cmpRes.json().catch(() => null);
      if (cmpJson && cmpJson.status !== "diverged") {
        return formatUpstreamChangelog(parsed, baseline, cmpJson, [], null, "", opts);
      }
    }
    const recentFiles = await fetchRecentCommitFilenames(env, parsed.upstreamRepo, commits.slice(0, baseIdx), 3);
    const synthCompare = {
      status: "ahead",
      ahead_by: baseIdx,
      html_url: `https://github.com/${parsed.upstreamRepo}/compare/${encodeURIComponent(baseline.sha.slice(0, 12))}...${encodeURIComponent(headSha.slice(0, 12))}`,
      commits: commits.slice(0, baseIdx).reverse(),
      files: recentFiles.map((filename) => ({ filename })),
    };
    return formatUpstreamChangelog(parsed, baseline, synthCompare, [], null, "", opts);
  }

  // Baseline is >= 10 commits behind (e.g. Linux LTS merge) or rebased: avoid 2 MB /compare payload in Cloudflare Worker.
  const recentFiles = await fetchRecentCommitFilenames(env, parsed.upstreamRepo, commits, 3);
  const manyCompare = {
    status: "many",
    ahead_by: "10+",
    html_url: `https://github.com/${parsed.upstreamRepo}/compare/${encodeURIComponent(baseline.sha.slice(0, 12))}...${encodeURIComponent(headSha.slice(0, 12))}`,
    commits: [...commits].reverse(),
    files: recentFiles.map((filename) => ({ filename })),
  };
  return formatUpstreamChangelog(parsed, baseline, manyCompare, [], null, "", opts);
}

export function createChangelog(opts = {}) {
  const cat = resolveCatalogOpts(opts);
  return {
    UPSTREAM_HIGH_RISK_PREFIXES,
    UPSTREAM_MEDIUM_RISK_PREFIXES,
    matchUpstreamRiskPrefix,
    assessUpstreamChangedFiles,
    FALLBACK_UPSTREAM_SOURCES,
    loadLiveSourcesConfig,
    parseChangelogTarget: (rawText, sourcesMap = null) => parseChangelogTarget(rawText, sourcesMap, cat),
    extractBaselineFromReleases: (releases, target) => extractBaselineFromReleases(releases, target, cat),
    renderChangelogPicker,
    shaMatchesPrefix,
    formatUpstreamChangelog: (
      target,
      baseline,
      compareData,
      fallbackCommits = [],
      headCommitPayload = null,
      errorMsg = "",
    ) => formatUpstreamChangelog(target, baseline, compareData, fallbackCommits, headCommitPayload, errorMsg, cat),
    fetchRecentCommitFilenames,
    renderChangelogMessage: (env, rawArgs = "") => renderChangelogMessage(env, rawArgs, cat),
  };
}
