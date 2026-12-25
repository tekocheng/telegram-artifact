/**
 * kernel-builder Telegram Bot — Cloudflare Workers (zero dependencies, stateless).
 *
 * Triggers GitHub Actions kernel builds, checks live run status, and cancels runs
 * directly from Telegram via interactive inline buttons or quick slash commands.
 *
 * Required Worker Secrets / Variables:
 *   TELEGRAM_BOT_TOKEN      - Bot token from @BotFather (Secret)
 *   TELEGRAM_WEBHOOK_SECRET - Random secret passed to Telegram setWebhook (Secret)
 *   ALLOWED_USER_IDS        - Comma-separated numeric Telegram user IDs (Secret/Var)
 *   GH_TOKEN                - GitHub Fine-Grained PAT with Actions: Read & write + Contents: Read & write on BOTH GH_REPO and TELEGRAM_REPO (Secret)
 * Optional Variables / Secrets:
 *   GH_REPO                     - Kernel builder "owner/repo" (default: "tekocheng/kernel-builder")
 *   TELEGRAM_REPO               - Telegram bot & news "owner/repo" (default: "tekocheng/telegram-artifact")
 *   GH_REF                      - Branch to dispatch on (default: "main")
 *   NEWS_CRON_ENABLED           - Set to "false" to pause Worker Cron dispatch of news-feed.yml
 *   LICENSE_ED25519_PRIVATE_KEY - Ed25519 signing key (PKCS#8 DER base64 or 64-char hex seed) for KerneLab Pro (Secret)
 *   KERNELAB_LICENSES           - Optional Cloudflare KV namespace binding (falls back to GitHub Draft Release asset)
 *   KERNELAB_LICENSE_REPO       - Repo hosting kernelab-pro-licenses draft asset (default: TELEGRAM_REPO / "tekocheng/telegram-artifact")
 *   PRO_CONTACT_LABEL           - Support/payment contact label (default: "617373686f6c65")
 *   PRO_PURCHASE_URL            - Public purchase/info URL (default: "https://github.com/tekocheng/kernelab-releases")
 *   PRO_PRICE_HINT              - Optional price hint text returned by GET /api/license/config
 */

import {
  verifyWebhookSecret,
  getAllowedUserIds,
  isAllowedUser,
  repoFromEnv,
  telegramRepoFromEnv,
  telegramRefFromEnv,
  workflowTargetRepo,
  sanitizeError,
  tgApi,
  isProtectedInternalTag,
} from "./src/core.js";
import {
  createOpsHealth,
  OPS_ACTIONS,
  getOpsAction,
  renderOpsMenu,
  renderOpsConfirm,
  parseTokenExpiryHeader,
  summarizeRunLogs,
  renderCheckCommandMessage,
  findStaleDuplicateRuns,
  summarizeQueueRuns,
  isValidRollbackTag,
  renderRollbackConfirm,
} from "./src/ops_health.js";
import {
  createReleasesDiff,
  parseAuditMarker,
  parseDiffCommand,
  parseCompatUname,
  renderCompatMessage,
  sanitizeVerifiedNote,
  parseVerifiedStamp,
  parseVerifyCommand,
  upsertVerifiedStamp,
} from "./src/releases_diff.js";
import {
  parseChannelStateFromReleases,
  summarizeChannelState,
  summarizeChannelTag,
  parseNewsStateFromReleases,
  parseNewsCommand,
  parseAnnounceCommand,
  renderAnnounceConfirm,
  extractAnnounceFromPreviewMessage,
  parseYankCommand,
  renderYankConfirm,
  extractYankFromPreviewMessage,
  summarizeNewsState,
  parseEditCaptionCommand,
  parsePinIndexCommand,
  parsePromoteAppCommand,
  parsePromoteCommand,
} from "./src/channel_news.js";
import {
  createChangelog,
  UPSTREAM_HIGH_RISK_PREFIXES,
  UPSTREAM_MEDIUM_RISK_PREFIXES,
  assessUpstreamChangedFiles,
  renderChangelogPicker,
} from "./src/changelog.js";
import { createCron } from "./src/cron.js";
import { createHandlers } from "./src/handlers.js";
import {
  createLicenseManager,
  DEFAULT_LICENSE_REPO,
  DEFAULT_CONTACT_LABEL,
  DEFAULT_PURCHASE_URL,
  DEFAULT_MAX_DEVICES,
  LICENSE_COMMANDS,
  licenseRepoFromEnv,
  normalizeLicenseKey,
  normalizeDeviceHash,
  maskLicenseKey,
  generateLicenseKey,
  base64UrlEncode,
  extractLicenseKeyFromToken,
  parseEd25519PrivateKeyToPkcs8,
  buildCanonicalPayload,
  signLicenseToken,
  getLicenseConfig,
  parseGenKeyCommand,
  parseSignKeyCommand,
  parseKeyArgCommand,
  parseRevokeKeyCommand,
} from "./src/license.js";

export const DEVICES = ["marble"];

export const AOSP_SOURCES = [
  "evolutionx",
  "pixelos",
  "bianca",
  "lineage",
  "crdroid",
  "infinityx",
  "lunaris",
];

export const MANAGERS = [
  { bit: 1, key: "kernelsu", input: "build_kernelsu", label: "KSU" },
  { bit: 2, key: "kernelsu-next", input: "build_kernelsu_next", label: "KSU-Next" },
  { bit: 4, key: "sukisu-nova", input: "build_sukisu_nova", label: "SukiSU" },
  { bit: 8, key: "bakasu", input: "build_bakasu", label: "BakaSU" },
  { bit: 16, key: "breksu", input: "build_breksu", label: "BreKSU" },
];

const MANAGER_MAX_MASK = MANAGERS.reduce((acc, m) => acc | m.bit, 0);

const MANAGER_BITS = new Set(MANAGERS.map((m) => m.bit));

export const KCONFIG_PRESETS = [
  { bit: 1, key: "bbr", label: "bbr" },
  { bit: 2, key: "ntsync", label: "ntsync" },
  { bit: 4, key: "mglru", label: "mglru" },
  { bit: 8, key: "ntfs3", label: "ntfs3" },
];

export const TOOLCHAINS_PZQQT = [
  "llvm-slim-23.1.8",
  "android-r510928",
  "android-r596125",
  "android-r614150",
  "alchemist-24",
  "llvm-23.1.8",
];

export const TOOLCHAINS_STANDARD = ["auto", ...TOOLCHAINS_PZQQT];

export const LKM_BRANCHES = ["calcite", "beryl", "vauxite"];

export const LKM_VARIANTS = [
  "KernelSU-Official",
  "KernelSU-Next",
  "SukiSU-Nova",
  "BakaSU",
  "KOWX712",
  "NoMount-only",
  "All",
];

export const BUILD_PRESETS = [
  {
    id: "aospa-daily",
    label: "AOSPA Daily",
    summary: "AOSPA | KSU-Next | SUSFS latest | ThinLTO | ntsync",
    workflow: "build-aospa.yml",
    inputs: {
      device: "marble",
      build_kernelsu: "false",
      build_kernelsu_next: "true",
      build_sukisu_nova: "false",
      build_bakasu: "false",
      build_breksu: "false",
      susfs: "latest",
      nomount: "none",
      droidspaces: "false",
      extra_kconfig: "ntsync",
      lto: "thin",
      uname_hash: "true",
      build_scope: "image-only",
      post_boot_tweaks: "false",
      draft_release: "false",
    },
  },
  {
    id: "aospa-gaming",
    label: "AOSPA Gaming",
    summary: "AOSPA | KSU-Next | SUSFS stable | NoMount | Droidspaces | Full LTO | ntsync, mglru",
    workflow: "build-aospa.yml",
    inputs: {
      device: "marble",
      build_kernelsu: "false",
      build_kernelsu_next: "true",
      build_sukisu_nova: "false",
      build_bakasu: "false",
      build_breksu: "false",
      susfs: "stable",
      nomount: "stable",
      droidspaces: "true",
      extra_kconfig: "ntsync, mglru",
      lto: "full",
      uname_hash: "true",
      build_scope: "image-only",
      post_boot_tweaks: "false",
      draft_release: "false",
    },
  },
  {
    id: "aospa-multi",
    label: "AOSPA Multi",
    summary: "AOSPA | KSU + KSU-Next + SukiSU | SUSFS latest | Menu | ntsync",
    workflow: "build-aospa.yml",
    inputs: {
      device: "marble",
      build_kernelsu: "true",
      build_kernelsu_next: "true",
      build_sukisu_nova: "true",
      build_bakasu: "false",
      build_breksu: "false",
      susfs: "latest",
      nomount: "none",
      droidspaces: "false",
      extra_kconfig: "ntsync",
      lto: "thin",
      uname_hash: "true",
      build_scope: "image-menu",
      post_boot_tweaks: "false",
      draft_release: "false",
    },
  },
  {
    id: "evox-daily",
    label: "EvoX Daily",
    summary: "Evolution X | KSU-Next | SUSFS latest | Menu | ntsync",
    workflow: "build-aosp.yml",
    inputs: {
      device: "marble",
      kernel_source: "evolutionx",
      build_kernelsu: "false",
      build_kernelsu_next: "true",
      build_sukisu_nova: "false",
      build_bakasu: "false",
      build_breksu: "false",
      susfs: "latest",
      nomount: "none",
      droidspaces: "false",
      extra_kconfig: "ntsync",
      lto: "thin",
      uname_hash: "true",
      build_scope: "image-menu",
      post_boot_tweaks: "false",
      draft_release: "false",
    },
  },
  {
    id: "los-daily",
    label: "Lineage Daily",
    summary: "LineageOS | KSU-Next | SUSFS latest | Menu | ntsync",
    workflow: "build-aosp.yml",
    inputs: {
      device: "marble",
      kernel_source: "lineage",
      build_kernelsu: "false",
      build_kernelsu_next: "true",
      build_sukisu_nova: "false",
      build_bakasu: "false",
      build_breksu: "false",
      susfs: "latest",
      nomount: "none",
      droidspaces: "false",
      extra_kconfig: "ntsync",
      lto: "thin",
      uname_hash: "true",
      build_scope: "image-menu",
      post_boot_tweaks: "false",
      draft_release: "false",
    },
  },
  {
    id: "melt-daily",
    label: "Melt Daily",
    summary: "Melt (HyperOS) | KernelSU | SUSFS latest | ntsync",
    workflow: "build-pzqqt.yml",
    inputs: {
      variant: "melt",
      susfs: "latest",
      uname_hash: "true",
      extra_kconfig: "ntsync",
      draft_release: "false",
    },
  },
  {
    id: "bouquet-daily",
    label: "Bouquet Daily",
    summary: "Bouquet (AOSP) | KernelSU | SUSFS latest",
    workflow: "build-pzqqt.yml",
    inputs: {
      variant: "bouquet",
      susfs: "latest",
      uname_hash: "true",
      extra_kconfig: "",
      draft_release: "false",
    },
  },
];

export function getBuildPreset(id) {
  const key = String(id || "").trim().toLowerCase();
  return BUILD_PRESETS.find((p) => p.id === key) || null;
}

export function renderPresetsMenu() {
  const lines = ["Build Presets", ""];
  for (const p of BUILD_PRESETS) {
    lines.push(`- ${p.id}: ${p.summary}`);
  }
  const rows = [];
  for (let i = 0; i < BUILD_PRESETS.length; i += 2) {
    const pair = BUILD_PRESETS.slice(i, i + 2).map((p) => ({
      text: p.label,
      callback_data: `preset:ask:${p.id}`,
    }));
    rows.push(pair);
  }
  rows.push([{ text: "Menu", callback_data: "menu:root" }]);
  return {
    text: lines.join("\n"),
    reply_markup: { inline_keyboard: rows },
  };
}

export function renderPresetConfirm(presetId) {
  const preset = getBuildPreset(presetId);
  if (!preset) return null;
  const activeInputs = Object.entries(preset.inputs)
    .filter(([, val]) => val !== "" && val !== "false")
    .map(([key, val]) => `${key}=${val}`);
  return {
    text: [
      `Confirm Preset: ${preset.label}`,
      `Workflow: ${preset.workflow}`,
      `Profile: ${preset.summary}`,
      `Inputs: ${activeInputs.join(", ")}`,
    ].join("\n"),
    reply_markup: {
      inline_keyboard: [
        [
          { text: "Confirm & Start", callback_data: `preset:go:${preset.id}` },
          { text: "Back", callback_data: "presets:list" },
        ],
        [{ text: "Menu", callback_data: "menu:root" }],
      ],
    },
  };
}

const SUSFS_CODES = { l: "latest", s: "stable", n: "none" };

const NOMOUNT_CODES = { n: "none", s: "stable", d: "dev" };

const LTO_CODES = { a: "auto", t: "thin", f: "full", n: "none" };

const SCOPE_CODES = { i: "image-only", f: "full", m: "image-menu" };

const PZQQT_VARIANTS = { b: "bouquet", m: "melt" };

const SUSFS_ORDER = ["l", "s", "n"];

const NOMOUNT_ORDER = ["n", "s", "d"];

const LTO_ORDER = ["a", "t", "f", "n"];

const SCOPE_ORDER = ["i", "f", "m"];

function nextIn(order, current) {
  const idx = order.indexOf(current);
  return order[(idx + 1) % order.length];
}

function defaultState(kind) {
  if (kind === "p") {
    return { kind: "p", m: 1, s: "l", nm: "n", d: 0, l: "a", sc: "i", h: 1, dr: 0, tw: 0, k: 0 };
  }
  if (kind === "a") {
    return { kind: "a", src: 0, m: 1, s: "l", nm: "n", d: 0, l: "a", sc: "m", h: 1, dr: 0, tw: 0, k: 0 };
  }
  if (kind === "l") {
    return { kind: "l", br: 0, vr: 0, nm: 1, dr: 0 };
  }
  return { kind: "z", v: "m", s: "l", h: 1, dr: 0, k: 0 };
}

export function encodeState(st, action = "") {
  const twSuffix = st.tw ? "1" : "";
  let base;
  if (st.kind === "p") {
    base = `p:${st.m}:${st.s}${st.nm}${st.d}${st.l}${st.sc}${st.h}${st.dr}${twSuffix}:${st.k}`;
  } else if (st.kind === "a") {
    base = `a:${st.src}:${st.m}:${st.s}${st.nm}${st.d}${st.l}${st.sc}${st.h}${st.dr}${twSuffix}:${st.k}`;
  } else if (st.kind === "l") {
    base = `l:${st.br}:${st.vr}:${st.nm ? 1 : 0}${st.dr ? 1 : 0}`;
  } else {
    base = `z:${st.v}${st.s}${st.h}${st.dr}:${st.k}`;
  }
  return action ? `${base}:${action}` : base;
}

export function decodeState(data) {
  const parts = String(data || "").split(":");
  const kind = parts[0];
  if (kind === "p" && parts.length >= 4) {
    const m = Number.parseInt(parts[1], 10);
    const f = parts[2];
    const k = Number.parseInt(parts[3], 10);
    if (!Number.isInteger(m) || m < 1 || m > MANAGER_MAX_MASK || (f.length !== 7 && f.length !== 8)) return null;
    if (!Number.isInteger(k) || k < 0 || k > 15) return null;
    const [s, nm, d, l, sc, h, dr, tw = "0"] = f;
    if (!SUSFS_CODES[s] || !NOMOUNT_CODES[nm] || !LTO_CODES[l] || !SCOPE_CODES[sc]) return null;
    return {
      state: { kind: "p", m, s, nm, d: d === "1" ? 1 : 0, l, sc, h: h === "0" ? 0 : 1, dr: dr === "1" ? 1 : 0, tw: tw === "1" ? 1 : 0, k },
      action: parts[4] || "",
    };
  }
  if (kind === "a" && parts.length >= 5) {
    const src = Number.parseInt(parts[1], 10);
    const m = Number.parseInt(parts[2], 10);
    const f = parts[3];
    const k = Number.parseInt(parts[4], 10);
    if (!Number.isInteger(src) || src < 0 || src >= AOSP_SOURCES.length) return null;
    if (!Number.isInteger(m) || m < 1 || m > MANAGER_MAX_MASK || (f.length !== 7 && f.length !== 8)) return null;
    if (!Number.isInteger(k) || k < 0 || k > 15) return null;
    const [s, nm, d, l, sc, h, dr, tw = "0"] = f;
    if (!SUSFS_CODES[s] || !NOMOUNT_CODES[nm] || !LTO_CODES[l] || !SCOPE_CODES[sc]) return null;
    return {
      state: { kind: "a", src, m, s, nm, d: d === "1" ? 1 : 0, l, sc, h: h === "0" ? 0 : 1, dr: dr === "1" ? 1 : 0, tw: tw === "1" ? 1 : 0, k },
      action: parts[5] || "",
    };
  }
  if (kind === "l" && parts.length >= 4) {
    const br = Number.parseInt(parts[1], 10);
    const vr = Number.parseInt(parts[2], 10);
    const f = parts[3];
    if (!Number.isInteger(br) || br < 0 || br >= LKM_BRANCHES.length) return null;
    if (!Number.isInteger(vr) || vr < 0 || vr >= LKM_VARIANTS.length) return null;
    if (f.length !== 2) return null;
    const [nm, dr] = f;
    return {
      state: { kind: "l", br, vr, nm: nm === "0" ? 0 : 1, dr: dr === "1" ? 1 : 0 },
      action: parts[4] || "",
    };
  }
  if (kind === "z" && parts.length >= 3) {
    const f = parts[1];
    const k = Number.parseInt(parts[2], 10);
    if ((f.length !== 4 && f.length !== 5) || !Number.isInteger(k) || k < 0 || k > 15) return null;
    const [v, s, h, dr] = f;
    if (!PZQQT_VARIANTS[v] || !SUSFS_CODES[s]) return null;
    return {
      state: { kind: "z", v, s, h: h === "0" ? 0 : 1, dr: dr === "1" ? 1 : 0, k },
      action: parts[3] || "",
    };
  }
  return null;
}

export function applyStateAction(st, action) {
  const next = { ...st };
  if (next.kind === "l") {
    if (action === "br") {
      next.br = (next.br + 1) % LKM_BRANCHES.length;
    } else if (action === "vr") {
      next.vr = (next.vr + 1) % LKM_VARIANTS.length;
      if (LKM_VARIANTS[next.vr] === "NoMount-only") next.nm = 1;
    } else if (action === "nm") {
      if (LKM_VARIANTS[next.vr] === "NoMount-only") {
        next.nm = 1;
      } else {
        next.nm = next.nm ? 0 : 1;
      }
    } else if (action === "dr") {
      next.dr = next.dr ? 0 : 1;
    }
    return next;
  }
  if (action.startsWith("m")) {
    const bit = Number.parseInt(action.slice(1), 10);
    if (MANAGER_BITS.has(bit)) {
      const toggled = next.m ^ bit;
      if (toggled !== 0) next.m = toggled;
    }
  } else if (action.startsWith("k")) {
    const bit = Number.parseInt(action.slice(1), 10);
    if ([1, 2, 4, 8].includes(bit)) next.k ^= bit;
  } else if (action === "src" && next.kind === "a") {
    next.src = (next.src + 1) % AOSP_SOURCES.length;
  } else if (action === "v" && next.kind === "z") {
    next.v = next.v === "m" ? "b" : "m";
  } else if (action === "s") {
    next.s = nextIn(SUSFS_ORDER, next.s);
  } else if (action === "nm" && next.kind !== "z") {
    next.nm = nextIn(NOMOUNT_ORDER, next.nm);
  } else if (action === "d" && next.kind !== "z") {
    next.d = next.d ? 0 : 1;
  } else if (action === "l" && next.kind !== "z") {
    next.l = nextIn(LTO_ORDER, next.l);
  } else if (action === "sc" && next.kind !== "z") {
    next.sc = nextIn(SCOPE_ORDER, next.sc);
  } else if (action === "h") {
    next.h = next.h ? 0 : 1;
  } else if (action === "dr") {
    next.dr = next.dr ? 0 : 1;
  } else if (action === "tw" && next.kind !== "z") {
    next.tw = next.tw ? 0 : 1;
  }
  return next;
}

function extraKconfigFromMask(mask) {
  return KCONFIG_PRESETS.filter((p) => (mask & p.bit) !== 0)
    .map((p) => p.key)
    .join(", ");
}

function managersFromMask(mask) {
  return MANAGERS.filter((m) => (mask & m.bit) !== 0).map((m) => m.key);
}

export function buildWorkflowPayload(st, overrides = {}) {
  const extraKconfig =
    overrides.extra_kconfig !== undefined ? overrides.extra_kconfig : extraKconfigFromMask(st.k);

  const managerInputs = {};
  for (const mgr of MANAGERS) {
    managerInputs[mgr.input] = (st.m & mgr.bit) ? "true" : "false";
  }

  if (st.kind === "p") {
    const inputs = {
      device: overrides.device || "marble",
      ...managerInputs,
      susfs: SUSFS_CODES[st.s],
      nomount: NOMOUNT_CODES[st.nm],
      droidspaces: st.d ? "true" : "false",
      extra_kconfig: extraKconfig,
      lto: LTO_CODES[st.l],
      uname_hash: st.h ? "true" : "false",
      build_scope: SCOPE_CODES[st.sc],
      post_boot_tweaks: st.tw ? "true" : "false",
      draft_release: st.dr ? "true" : "false",
    };
    if (overrides.source_ref) inputs.source_ref = overrides.source_ref;
    if (overrides.kernel_name) inputs.kernel_name = overrides.kernel_name;
    if (overrides.toolchain) inputs.toolchain = overrides.toolchain;
    return {
      workflow: "build-aospa.yml",
      label: `AOSPA (${managersFromMask(st.m).join(",")})`,
      inputs,
    };
  }

  if (st.kind === "a") {
    const source = AOSP_SOURCES[st.src];
    const inputs = {
      device: overrides.device || "marble",
      kernel_source: source,
      ...managerInputs,
      susfs: SUSFS_CODES[st.s],
      nomount: NOMOUNT_CODES[st.nm],
      droidspaces: st.d ? "true" : "false",
      extra_kconfig: extraKconfig,
      lto: LTO_CODES[st.l],
      uname_hash: st.h ? "true" : "false",
      build_scope: SCOPE_CODES[st.sc],
      post_boot_tweaks: st.tw ? "true" : "false",
      draft_release: st.dr ? "true" : "false",
    };
    if (overrides.source_ref) inputs.source_ref = overrides.source_ref;
    if (overrides.kernel_name) inputs.kernel_name = overrides.kernel_name;
    if (overrides.toolchain) inputs.toolchain = overrides.toolchain;
    return {
      workflow: "build-aosp.yml",
      label: `AOSP / ${source} (${managersFromMask(st.m).join(",")})`,
      inputs,
    };
  }

  if (st.kind === "l") {
    const branch = LKM_BRANCHES[st.br];
    const variant = LKM_VARIANTS[st.vr];
    const includeNomount = variant === "NoMount-only" ? "true" : (st.nm ? "true" : "false");
    const inputs = {
      source_branch: branch,
      ksu_variant: variant,
      include_nomount: includeNomount,
      ccache: overrides.ccache || "true",
      debug_mode: overrides.debug_mode || "false",
      draft_release: st.dr ? "true" : "false",
    };
    if (overrides.kernel_ref) inputs.kernel_ref = overrides.kernel_ref;
    if (overrides.ksu_ref) inputs.ksu_ref = overrides.ksu_ref;
    if (overrides.nomount_ref) inputs.nomount_ref = overrides.nomount_ref;
    return {
      workflow: "build-aospa-lkm.yml",
      label: `AOSPA LKM (${branch}, ${variant}, nomount=${includeNomount})`,
      inputs,
    };
  }

  const variant = PZQQT_VARIANTS[st.v];
  const inputs = {
    variant,
    susfs: SUSFS_CODES[st.s],
    uname_hash: st.h ? "true" : "false",
    extra_kconfig: extraKconfig,
    draft_release: st.dr ? "true" : "false",
  };
  if (overrides.kernel_ref) inputs.kernel_ref = overrides.kernel_ref;
  if (overrides.kernel_name) inputs.kernel_name = overrides.kernel_name;
  if (overrides.toolchain) inputs.toolchain = overrides.toolchain;
  return {
    workflow: "build-pzqqt.yml",
    label: `Pzqqt ${variant}`,
    inputs,
  };
}

export function renderRootMenu() {
  return {
    text: [
      "Kernel Builder Control",
      "",
      "Select a workflow to build:",
    ].join("\n"),
    reply_markup: {
      inline_keyboard: [
        [
          { text: "Build Kernel AOSPA", callback_data: encodeState(defaultState("p")) },
          { text: "AOSPA LKM", callback_data: encodeState(defaultState("l")) },
        ],
        [
          { text: "Build Kernel AOSP", callback_data: encodeState(defaultState("a")) },
          { text: "Melt (HyperOS)", callback_data: encodeState({ ...defaultState("z"), v: "m" }) },
          { text: "Bouquet (AOSP)", callback_data: encodeState({ ...defaultState("z"), v: "b" }) },
        ],
        [
          { text: "Quick Presets", callback_data: "presets:list" },
          { text: "Ops", callback_data: "ops:list" },
          { text: "Health", callback_data: "health:refresh" },
        ],
        [
          { text: "Workflow Status", callback_data: "status:refresh" },
          { text: "Queue", callback_data: "queue:refresh" },
          { text: "Rollback", callback_data: "rb:list:" },
        ],
        [
          { text: "Stats", callback_data: "stats:f:" },
          { text: "Latest Releases", callback_data: "latest:refresh" },
          { text: "Channel", callback_data: "chan:view" },
        ],
        [
          { text: "Drafts", callback_data: "draft:list" },
          { text: "Changelog", callback_data: "cl:menu" },
          { text: "News", callback_data: "news:view" },
        ],
      ],
    },
  };
}

export function renderMenu(st) {
  if (st.kind === "l") {
    const branch = LKM_BRANCHES[st.br];
    const variant = LKM_VARIANTS[st.vr];
    const nmOn = variant === "NoMount-only" ? true : Boolean(st.nm);
    const text = [
      "Build AOSPA LKM (marble)",
      `Branch: ${branch} | Variant: ${variant}`,
      `NoMount LKM + Metamodule ZIP: ${nmOn ? "ON" : "OFF"} | Draft: ${st.dr ? "ON" : "OFF"}`,
    ].join("\n");
    return {
      text,
      reply_markup: {
        inline_keyboard: [
          [
            { text: `Branch: ${branch}`, callback_data: encodeState(st, "br") },
            { text: `Variant: ${variant}`, callback_data: encodeState(st, "vr") },
          ],
          [
            { text: `NoMount: ${nmOn ? "ON" : "OFF"}`, callback_data: encodeState(st, "nm") },
            { text: `Draft: ${st.dr ? "ON" : "OFF"}`, callback_data: encodeState(st, "dr") },
          ],
          [
            { text: "Menu", callback_data: "menu:root" },
            { text: "Start Build", callback_data: encodeState(st, "go") },
          ],
        ],
      },
    };
  }

  const kcText = extraKconfigFromMask(st.k) || "none";
  const kcRow = KCONFIG_PRESETS.map((p) => ({
    text: `${(st.k & p.bit) ? "[x]" : "[ ]"} ${p.label}`,
    callback_data: encodeState(st, `k${p.bit}`),
  }));

  if (st.kind === "z") {
    const variant = PZQQT_VARIANTS[st.v];
    const text = [
      "Build Kernel Bouquet / Melt",
      `Variant: ${variant} | LTO: thin`,
      `SUSFS: ${SUSFS_CODES[st.s]} | Hash: ${st.h ? "ON" : "OFF"} | Draft: ${st.dr ? "ON" : "OFF"}`,
      `Extra Kconfig: ${kcText}`,
    ].join("\n");
    return {
      text,
      reply_markup: {
        inline_keyboard: [
          [
            { text: `Variant: ${variant}`, callback_data: encodeState(st, "v") },
            { text: `SUSFS: ${SUSFS_CODES[st.s]}`, callback_data: encodeState(st, "s") },
          ],
          [
            { text: `Uname Hash: ${st.h ? "ON" : "OFF"}`, callback_data: encodeState(st, "h") },
            { text: `Draft: ${st.dr ? "ON" : "OFF"}`, callback_data: encodeState(st, "dr") },
          ],
          kcRow,
          [
            { text: "Menu", callback_data: "menu:root" },
            { text: "Start Build", callback_data: encodeState(st, "go") },
          ],
        ],
      },
    };
  }

  const mgrBtns = MANAGERS.map((m) => ({
    text: `${(st.m & m.bit) ? "[x]" : "[ ]"} ${m.label}`,
    callback_data: encodeState(st, `m${m.bit}`),
  }));
  const mgrRows = [];
  const perRow = mgrBtns.length > 4 ? 3 : 4;
  for (let i = 0; i < mgrBtns.length; i += perRow) {
    mgrRows.push(mgrBtns.slice(i, i + perRow));
  }

  const isAosp = st.kind === "a";
  const title = isAosp
    ? `Build Kernel AOSP (${AOSP_SOURCES[st.src]})`
    : "Build Kernel AOSPA (aospa-shadedark)";

  const text = [
    title,
    `Managers: ${managersFromMask(st.m).join(", ")}`,
    `Scope: ${SCOPE_CODES[st.sc]} | LTO: ${LTO_CODES[st.l]}`,
    `SUSFS: ${SUSFS_CODES[st.s]} | NoMount: ${NOMOUNT_CODES[st.nm]} | Droidspaces: ${st.d ? "ON" : "OFF"}`,
    `Hash: ${st.h ? "ON" : "OFF"} | Tweaks: ${st.tw ? "ON" : "OFF"} | Draft: ${st.dr ? "ON" : "OFF"} | Kconfig: ${kcText}`,
  ].join("\n");

  const rows = [];
  if (isAosp) {
    rows.push([{ text: `ROM Source: ${AOSP_SOURCES[st.src]} >`, callback_data: encodeState(st, "src") }]);
  }
  rows.push(
    ...mgrRows,
    [
      { text: `SUSFS: ${SUSFS_CODES[st.s]}`, callback_data: encodeState(st, "s") },
      { text: `NoMount: ${NOMOUNT_CODES[st.nm]}`, callback_data: encodeState(st, "nm") },
      { text: `Droidspaces: ${st.d ? "ON" : "OFF"}`, callback_data: encodeState(st, "d") },
    ],
    [
      { text: `LTO: ${LTO_CODES[st.l]}`, callback_data: encodeState(st, "l") },
      { text: `Scope: ${SCOPE_CODES[st.sc]}`, callback_data: encodeState(st, "sc") },
    ],
    [
      { text: `Hash: ${st.h ? "ON" : "OFF"}`, callback_data: encodeState(st, "h") },
      { text: `Tweaks: ${st.tw ? "ON" : "OFF"}`, callback_data: encodeState(st, "tw") },
      { text: `Draft: ${st.dr ? "ON" : "OFF"}`, callback_data: encodeState(st, "dr") },
    ],
    kcRow,
    [
      { text: "Menu", callback_data: "menu:root" },
      { text: "Start Build", callback_data: encodeState(st, "go") },
    ]
  );

  return { text, reply_markup: { inline_keyboard: rows } };
}

export function parseQuickCommand(cmd, argsText) {
  const rawTokens = String(argsText || "")
    .trim()
    .split(/\s+/)
    .filter(Boolean);

  // Merge comma-separated continuations like "kconfig=ntsync, mglru" into one token.
  const tokens = [];
  for (const tok of rawTokens) {
    if (
      tokens.length > 0 &&
      tokens[tokens.length - 1].endsWith(",") &&
      /^(?:kconfig|extra_kconfig)=/i.test(tokens[tokens.length - 1])
    ) {
      tokens[tokens.length - 1] += tok;
    } else {
      tokens.push(tok);
    }
  }

  let st;
  const overrides = {};
  let managerSet = false;
  let kconfigTokens = [];

  const aospAlias = { evox: "evolutionx", "evolution-x": "evolutionx", los: "lineage", "pixel-os": "pixelos", "bianca-project": "bianca" };

  if (cmd === "aospa") {
    st = defaultState("p");
  } else if (cmd === "aosp") {
    st = defaultState("a");
    if (tokens.length > 0 && !tokens[0].includes("=")) {
      const rawSrc = tokens[0].toLowerCase();
      const idx = AOSP_SOURCES.indexOf(aospAlias[rawSrc] || rawSrc);
      if (idx !== -1) {
        st.src = idx;
        tokens.shift();
      }
    }
  } else if (cmd === "melt" || cmd === "bouquet") {
    st = { ...defaultState("z"), v: cmd === "melt" ? "m" : "b" };
  } else {
    return null;
  }

  const mgrAlias = {
    ksu: 1,
    kernelsu: 1,
    "ksu-next": 2,
    ksunext: 2,
    "kernelsu-next": 2,
    next: 2,
    sukisu: 4,
    suki: 4,
    "sukisu-nova": 4,
    nova: 4,
    bakasu: 8,
    baka: 8,
    breksu: 16,
    bre: 16,
  };
  const revSusfs = { latest: "l", stable: "s", none: "n", off: "n" };
  const revNomount = { none: "n", off: "n", stable: "s", dev: "d" };
  const revLto = { auto: "a", thin: "t", full: "f", none: "n", off: "n" };
  const revScope = { "image-only": "i", image: "i", full: "f", "image-menu": "m", menu: "m" };

  for (const raw of tokens) {
    const low = raw.toLowerCase();
    if (mgrAlias[low]) {
      if (st.kind === "z") {
        return { error: "Melt/Bouquet always uses built-in KernelSU (other managers are not supported)." };
      }
      if (!managerSet) {
        st.m = 0;
        managerSet = true;
      }
      st.m |= mgrAlias[low];
      continue;
    }
    if (low === "droidspaces") {
      if (st.kind === "z") {
        return { error: "Melt/Bouquet does not support 'droidspaces'." };
      }
      st.d = 1;
      continue;
    }
    if (low === "draft") {
      st.dr = 1;
      continue;
    }
    if (low === "nohash") {
      st.h = 0;
      continue;
    }
    if (low === "tweaks" || low === "post_boot_tweaks" || low === "notweaks") {
      if (st.kind === "z") {
        return { error: "Melt/Bouquet does not support 'post_boot_tweaks' (uses native Pzqqt AnyKernel3)." };
      }
      st.tw = low === "notweaks" ? 0 : 1;
      continue;
    }
    const eq = raw.indexOf("=");
    if (eq === -1) {
      return { error: `Unknown argument: '${raw}'` };
    }
    const key = raw.slice(0, eq).toLowerCase();
    const val = raw.slice(eq + 1);
    const valLow = val.toLowerCase();

    if (key === "source" && st.kind === "a") {
      const idx = AOSP_SOURCES.indexOf(aospAlias[valLow] || valLow);
      if (idx === -1) return { error: `Invalid AOSP source: '${val}'. Choices: ${AOSP_SOURCES.join(", ")}` };
      st.src = idx;
    } else if (key === "device" || key === "dev") {
      if (st.kind === "z") {
        return { error: "Melt/Bouquet only supports 'marble' (device cannot be changed)." };
      }
      if (!DEVICES.includes(valLow)) {
        return { error: `Unknown device '${val}'. Choices: ${DEVICES.join(", ")}` };
      }
      overrides.device = valLow;
    } else if (key === "susfs") {
      if (!revSusfs[valLow]) return { error: "susfs must be latest, stable, or none" };
      st.s = revSusfs[valLow];
    } else if (key === "nomount") {
      if (st.kind === "z") return { error: "Melt/Bouquet does not support 'nomount'." };
      if (!revNomount[valLow]) return { error: "nomount must be none, stable, or dev" };
      st.nm = revNomount[valLow];
    } else if (key === "droidspaces") {
      if (st.kind === "z") return { error: "Melt/Bouquet does not support 'droidspaces'." };
      st.d = valLow === "true" || valLow === "1" || valLow === "on" || valLow === "yes" ? 1 : 0;
    } else if (key === "lto") {
      if (st.kind === "z") return { error: "Melt/Bouquet is locked to ThinLTO (lto cannot be changed)." };
      if (!revLto[valLow]) return { error: "lto must be auto, thin, full, or none" };
      st.l = revLto[valLow];
    } else if (key === "scope") {
      if (st.kind === "z") return { error: "Melt/Bouquet does not support 'scope'." };
      if (!revScope[valLow]) return { error: "scope must be image-only, full, or image-menu" };
      st.sc = revScope[valLow];
    } else if (key === "hash" || key === "uname_hash") {
      st.h = valLow === "false" || valLow === "0" || valLow === "off" || valLow === "no" ? 0 : 1;
    } else if (key === "draft" || key === "draft_release") {
      st.dr = valLow === "true" || valLow === "1" || valLow === "on" || valLow === "yes" ? 1 : 0;
    } else if (key === "tweaks" || key === "post_boot_tweaks") {
      if (st.kind === "z") {
        return { error: "Melt/Bouquet does not support 'post_boot_tweaks' (uses native Pzqqt AnyKernel3)." };
      }
      st.tw = valLow === "true" || valLow === "1" || valLow === "on" || valLow === "yes" ? 1 : 0;
    } else if (key === "kconfig" || key === "extra_kconfig") {
      const cleaned = val
        .split(",")
        .map((part) => part.trim())
        .filter(Boolean);
      kconfigTokens.push(...cleaned);
    } else if (key === "ref" || key === "source_ref" || key === "kernel_ref") {
      if (st.kind === "z") overrides.kernel_ref = val;
      else overrides.source_ref = val;
    } else if (key === "name" || key === "kernel_name") {
      overrides.kernel_name = val;
    } else if (key === "toolchain" || key === "tc") {
      const allowedTc = st.kind === "z" ? TOOLCHAINS_PZQQT : TOOLCHAINS_STANDARD;
      if (!allowedTc.includes(valLow)) {
        return { error: `Invalid toolchain '${val}'. Choices: ${allowedTc.join(", ")}` };
      }
      overrides.toolchain = valLow;
    } else {
      return { error: `Unknown option: '${key}'` };
    }
  }

  if (kconfigTokens.length > 0) {
    overrides.extra_kconfig = kconfigTokens.join(", ");
  }

  return buildWorkflowPayload(st, overrides);
}

export function parseLkmCommand(argsText) {
  const tokens = String(argsText || "")
    .trim()
    .split(/\s+/)
    .filter(Boolean);

  const st = defaultState("l");
  const overrides = {};
  let nomountExplicit = false;

  const variantAlias = {
    ksu: "KernelSU-Official",
    official: "KernelSU-Official",
    kernelsu: "KernelSU-Official",
    "kernelsu-official": "KernelSU-Official",
    "ksu-next": "KernelSU-Next",
    ksunext: "KernelSU-Next",
    next: "KernelSU-Next",
    "kernelsu-next": "KernelSU-Next",
    sukisu: "SukiSU-Nova",
    nova: "SukiSU-Nova",
    "sukisu-nova": "SukiSU-Nova",
    bakasu: "BakaSU",
    baka: "BakaSU",
    kowx: "KOWX712",
    kowx712: "KOWX712",
    "nomount-only": "NoMount-only",
    nomount: "NoMount-only",
    "nm-only": "NoMount-only",
    all: "All",
  };

  for (const raw of tokens) {
    const low = raw.toLowerCase();
    if (!raw.includes("=")) {
      if (LKM_BRANCHES.includes(low)) {
        st.br = LKM_BRANCHES.indexOf(low);
        continue;
      }
      if (variantAlias[low]) {
        st.vr = LKM_VARIANTS.indexOf(variantAlias[low]);
        if (variantAlias[low] === "NoMount-only" && !nomountExplicit) st.nm = 1;
        continue;
      }
      if (low === "nonomount" || low === "no-nomount") {
        st.nm = 0;
        nomountExplicit = true;
        continue;
      }
      if (low === "draft") {
        st.dr = 1;
        continue;
      }
      if (low === "debug") {
        overrides.debug_mode = "true";
        continue;
      }
      if (low === "noccache") {
        overrides.ccache = "false";
        continue;
      }
      return { error: `Unknown /lkm option: '${raw}'` };
    }

    const eq = raw.indexOf("=");
    const key = raw.slice(0, eq).toLowerCase();
    const val = raw.slice(eq + 1).trim();
    const valLow = val.toLowerCase();

    if (key === "branch" || key === "source_branch") {
      if (!LKM_BRANCHES.includes(valLow)) {
        return { error: `Invalid AOSPA branch '${val}'. Choices: ${LKM_BRANCHES.join(", ")}` };
      }
      st.br = LKM_BRANCHES.indexOf(valLow);
    } else if (key === "variant" || key === "ksu" || key === "ksu_variant") {
      const mapped = variantAlias[valLow];
      if (!mapped) {
        return { error: `Invalid LKM variant '${val}'. Choices: ${LKM_VARIANTS.join(", ")}` };
      }
      st.vr = LKM_VARIANTS.indexOf(mapped);
    } else if (key === "nomount" || key === "include_nomount") {
      st.nm = valLow === "false" || valLow === "0" || valLow === "off" || valLow === "no" ? 0 : 1;
      nomountExplicit = true;
    } else if (key === "ref" || key === "kernel_ref") {
      overrides.kernel_ref = val;
    } else if (key === "ksu_ref") {
      overrides.ksu_ref = val;
    } else if (key === "nomount_ref") {
      overrides.nomount_ref = val;
    } else if (key === "ccache") {
      overrides.ccache = valLow === "false" || valLow === "0" || valLow === "off" || valLow === "no" ? "false" : "true";
    } else if (key === "debug" || key === "debug_mode") {
      overrides.debug_mode = valLow === "true" || valLow === "1" || valLow === "on" || valLow === "yes" ? "true" : "false";
    } else if (key === "draft" || key === "draft_release") {
      st.dr = valLow === "true" || valLow === "1" || valLow === "on" || valLow === "yes" ? 1 : 0;
    } else {
      return { error: `Unknown /lkm parameter: '${key}'` };
    }
  }

  const chosenVariant = LKM_VARIANTS[st.vr];
  if (chosenVariant === "NoMount-only" && st.nm === 0) {
    return { error: "NoMount-only requires include_nomount=true." };
  }
  if ((chosenVariant === "All" || chosenVariant === "NoMount-only") && overrides.ksu_ref) {
    return { error: "ksu_ref cannot be used with All or NoMount-only." };
  }

  return buildWorkflowPayload(st, overrides);
}

export const DRYRUN_SOURCES = ["all", "aospa-shadedark", ...AOSP_SOURCES];

const DRYRUN_MANAGERS = ["none", "kernelsu", "kernelsu-next", "sukisu-nova", "bakasu", "breksu"];

function mergeKconfigTokens(argsText) {
  const rawTokens = String(argsText || "")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  const tokens = [];
  for (const tok of rawTokens) {
    if (
      tokens.length > 0 &&
      tokens[tokens.length - 1].endsWith(",") &&
      /^(?:kconfig|extra_kconfig|override_extra_kconfig|manager|mgr|override_manager)=/i.test(tokens[tokens.length - 1])
    ) {
      tokens[tokens.length - 1] += tok;
    } else {
      tokens.push(tok);
    }
  }
  return tokens;
}

export function parseRebuildCommand(argsText) {
  const tokens = mergeKconfigTokens(argsText);
  if (tokens.length === 0) {
    return {
      error: "Format: /rebuild <tag|run_id> [manager=...] [susfs=stable|latest|none] [nomount=stable|dev|none] [lto=thin|none|full] [kconfig=...] [index=1] [dry]",
    };
  }
  const target = tokens.shift();
  if (!/^[A-Za-z0-9._/-]{1,128}$/.test(target)) {
    return { error: `Invalid tag or run_id: '${target}'` };
  }
  const isRunId = /^\d+$/.test(target);
  const inputs = {
    release_tag: isRunId ? "" : target,
    run_id: isRunId ? target : "",
    artifact_index: "1",
    override_manager: "",
    override_susfs: "",
    override_nomount: "",
    override_lto: "",
    override_extra_kconfig: "",
    dry_run: "false",
  };
  const mgrMap = {
    ksu: "kernelsu",
    kernelsu: "kernelsu",
    "ksu-next": "kernelsu-next",
    ksunext: "kernelsu-next",
    "kernelsu-next": "kernelsu-next",
    next: "kernelsu-next",
    sukisu: "sukisu-nova",
    suki: "sukisu-nova",
    "sukisu-nova": "sukisu-nova",
    nova: "sukisu-nova",
    bakasu: "bakasu",
    baka: "bakasu",
    all: "all",
    breksu: "breksu",
    bre: "breksu",
  };
  const allowedRebuildMgrs = new Set([...MANAGERS.map((m) => m.key), "all"]);
  const kconfigParts = [];

  for (const raw of tokens) {
    const low = raw.toLowerCase();
    if (low === "dry" || low === "dryrun" || low === "dry_run") {
      inputs.dry_run = "true";
      continue;
    }
    if (!raw.includes("=")) {
      return { error: `Unknown /rebuild option: '${raw}'` };
    }
    const eq = raw.indexOf("=");
    const key = raw.slice(0, eq).toLowerCase();
    const val = raw.slice(eq + 1).trim();
    const valLow = val.toLowerCase();
    if (key === "susfs" || key === "override_susfs") {
      const mapped = valLow === "off" ? "none" : valLow;
      if (!["none", "latest", "stable"].includes(mapped)) {
        return { error: `Invalid SUSFS: '${val}'. Choices: none, latest, stable` };
      }
      inputs.override_susfs = mapped;
    } else if (key === "nomount" || key === "override_nomount") {
      const mapped = valLow === "off" ? "none" : valLow;
      if (!["none", "dev", "stable"].includes(mapped)) {
        return { error: `Invalid NoMount: '${val}'. Choices: none, dev, stable` };
      }
      inputs.override_nomount = mapped;
    } else if (key === "lto" || key === "override_lto") {
      if (!["auto", "thin", "none", "full"].includes(valLow)) {
        return { error: `Invalid LTO: '${val}'. Choices: auto, thin, none, full` };
      }
      inputs.override_lto = valLow;
    } else if (key === "manager" || key === "mgr" || key === "override_manager") {
      const rawParts = val.split(",").map((p) => p.trim().toLowerCase()).filter(Boolean);
      if (rawParts.length === 0) return { error: "Manager override cannot be empty." };
      const mapped = [];
      for (const part of rawParts) {
        const norm = mgrMap[part] || part;
        if (!allowedRebuildMgrs.has(norm)) {
          return { error: `Invalid manager: '${part}'. Choices: ${[...allowedRebuildMgrs].join(", ")}` };
        }
        if (!mapped.includes(norm)) mapped.push(norm);
      }
      inputs.override_manager = mapped.join(",");
    } else if (key === "kconfig" || key === "extra_kconfig" || key === "override_extra_kconfig") {
      const parts = val.split(",").map((p) => p.trim()).filter(Boolean);
      kconfigParts.push(...parts);
    } else if (key === "index" || key === "artifact_index") {
      if (!/^[1-9]\d*$/.test(val)) return { error: `index must be an integer >= 1: '${val}'` };
      inputs.artifact_index = val;
    } else if (key === "dry" || key === "dry_run") {
      inputs.dry_run = valLow === "true" || valLow === "1" || valLow === "yes" ? "true" : "false";
    } else {
      return { error: `Unknown /rebuild parameter: '${key}'` };
    }
  }
  if (kconfigParts.length > 0) {
    inputs.override_extra_kconfig = kconfigParts.join(", ");
  }

  return {
    workflow: "reproduce.yml",
    label: `Reproduce (${isRunId ? `run #${target}` : target}${inputs.dry_run === "true" ? ", dry-run" : ""})`,
    inputs,
  };
}

export function parseDryRunCommand(argsText) {
  const tokens = mergeKconfigTokens(argsText);
  const inputs = {
    device: "marble",
    kernel_source: "all",
    source_ref: "",
    manager: "kernelsu-next",
    manager_ref: "",
    susfs: "latest",
    nomount: "none",
    droidspaces: "false",
    extra_kconfig: "",
    toolchain: "auto",
    lto: "auto",
    send_telegram: "true",
  };
  const mgrAlias = {
    none: "none",
    stock: "none",
    ksu: "kernelsu",
    kernelsu: "kernelsu",
    "ksu-next": "kernelsu-next",
    ksunext: "kernelsu-next",
    "kernelsu-next": "kernelsu-next",
    next: "kernelsu-next",
    sukisu: "sukisu-nova",
    suki: "sukisu-nova",
    "sukisu-nova": "sukisu-nova",
    nova: "sukisu-nova",
    bakasu: "bakasu",
    baka: "bakasu",
    breksu: "breksu",
    bre: "breksu",
  };
  const srcAlias = {
    aospa: "aospa-shadedark",
    evox: "evolutionx",
    "evolution-x": "evolutionx",
    los: "lineage",
    "pixel-os": "pixelos",
    "bianca-project": "bianca",
  };

  if (tokens.length > 0 && !tokens[0].includes("=")) {
    const first = tokens[0].toLowerCase();
    const mappedSrc = srcAlias[first] || first;
    if (DRYRUN_SOURCES.includes(mappedSrc)) {
      inputs.kernel_source = mappedSrc;
      tokens.shift();
    }
  }

  const kconfigParts = [];
  for (const raw of tokens) {
    const low = raw.toLowerCase();
    if (mgrAlias[low]) {
      inputs.manager = mgrAlias[low];
      continue;
    }
    if (low === "droidspaces" || low === "ds") {
      inputs.droidspaces = "true";
      continue;
    }
    if (low === "nodroidspaces") {
      inputs.droidspaces = "false";
      continue;
    }
    if (low === "notg" || low === "quiet") {
      inputs.send_telegram = "false";
      continue;
    }
    if (low === "tg") {
      inputs.send_telegram = "true";
      continue;
    }
    if (!raw.includes("=")) {
      return { error: `Unknown /dryrun option: '${raw}'` };
    }
    const eq = raw.indexOf("=");
    const key = raw.slice(0, eq).toLowerCase();
    const val = raw.slice(eq + 1).trim();
    const valLow = val.toLowerCase();
    if (key === "source" || key === "rom" || key === "kernel_source") {
      const mappedSrc = srcAlias[valLow] || valLow;
      if (!DRYRUN_SOURCES.includes(mappedSrc)) {
        return { error: `Invalid /dryrun source: '${val}'. Choices: ${DRYRUN_SOURCES.join(", ")}` };
      }
      inputs.kernel_source = mappedSrc;
    } else if (key === "device" || key === "dev") {
      if (!DEVICES.includes(valLow)) {
        return { error: `Unknown device '${val}'. Choices: ${DEVICES.join(", ")}` };
      }
      inputs.device = valLow;
    } else if (key === "manager" || key === "mgr") {
      const mappedMgr = mgrAlias[valLow] || valLow;
      if (!DRYRUN_MANAGERS.includes(mappedMgr)) {
        return { error: `Invalid manager: '${val}'. Choices: ${DRYRUN_MANAGERS.join(", ")}` };
      }
      inputs.manager = mappedMgr;
    } else if (key === "susfs") {
      const mapped = valLow === "off" ? "none" : valLow;
      if (!["none", "latest", "stable"].includes(mapped)) {
        return { error: `Invalid SUSFS: '${val}'. Choices: none, latest, stable` };
      }
      inputs.susfs = mapped;
    } else if (key === "nomount" || key === "nm") {
      const mapped = valLow === "off" ? "none" : valLow;
      if (!["none", "dev", "stable"].includes(mapped)) {
        return { error: `Invalid NoMount: '${val}'. Choices: none, dev, stable` };
      }
      inputs.nomount = mapped;
    } else if (key === "lto") {
      const mapped = valLow === "off" ? "none" : valLow;
      if (!["auto", "thin", "none", "full"].includes(mapped)) {
        return { error: `Invalid LTO: '${val}'. Choices: auto, thin, none, full` };
      }
      inputs.lto = mapped;
    } else if (key === "toolchain" || key === "tc") {
      if (!TOOLCHAINS_STANDARD.includes(valLow)) {
        return { error: `Invalid toolchain: '${val}'. Choices: ${TOOLCHAINS_STANDARD.join(", ")}` };
      }
      inputs.toolchain = valLow;
    } else if (key === "kconfig" || key === "extra_kconfig") {
      if (val) kconfigParts.push(val);
    } else if (key === "ref" || key === "source_ref") {
      inputs.source_ref = val;
    } else if (key === "manager_ref") {
      inputs.manager_ref = val;
    } else if (key === "droidspaces" || key === "ds") {
      inputs.droidspaces = valLow === "true" || valLow === "1" || valLow === "on" || valLow === "yes" ? "true" : "false";
    } else if (key === "tg" || key === "send_telegram") {
      inputs.send_telegram = valLow === "false" || valLow === "0" || valLow === "no" ? "false" : "true";
    } else {
      return { error: `Unknown /dryrun parameter: '${key}'` };
    }
  }
  if (kconfigParts.length > 0) inputs.extra_kconfig = kconfigParts.join(", ");

  return {
    workflow: "dry-run.yml",
    label: `Dry-Run (${inputs.kernel_source}, ${inputs.manager}, susfs=${inputs.susfs})`,
    inputs,
  };
}

export function parsePreflightCommand(argsText) {
  const tokens = mergeKconfigTokens(argsText);
  const inputs = {
    device: "marble",
    kernel_source: "evolutionx",
    source_ref: "",
    susfs: "latest",
    extra_kconfig: "",
    notify_telegram: "true",
  };
  const srcAlias = {
    aospa: "aospa-shadedark",
    evox: "evolutionx",
    "evolution-x": "evolutionx",
    los: "lineage",
    "pixel-os": "pixelos",
    "bianca-project": "bianca",
  };
  const validSources = new Set(["aospa-shadedark", ...AOSP_SOURCES]);
  const kconfigParts = [];

  for (const tok of tokens) {
    const low = tok.toLowerCase();
    if (!tok.includes("=")) {
      const mappedSrc = srcAlias[low] || low;
      if (validSources.has(mappedSrc)) {
        inputs.kernel_source = mappedSrc;
      } else if (["latest", "stable", "none"].includes(low)) {
        inputs.susfs = low;
      } else if (low === "notg" || low === "no-tg" || low === "silent") {
        inputs.notify_telegram = "false";
      } else {
        kconfigParts.push(tok);
      }
      continue;
    }
    const eq = tok.indexOf("=");
    const key = tok.slice(0, eq).toLowerCase();
    const val = tok.slice(eq + 1).trim();
    const valLow = val.toLowerCase();
    if (key === "source" || key === "src" || key === "rom" || key === "kernel_source") {
      const mapped = srcAlias[valLow] || valLow;
      if (!validSources.has(mapped)) {
        return { error: `Unknown kernel source '${val}'. Choices: ${[...validSources].join(", ")}` };
      }
      inputs.kernel_source = mapped;
    } else if (key === "device" || key === "dev") {
      if (!DEVICES.includes(valLow)) {
        return { error: `Unknown device '${val}'. Choices: ${DEVICES.join(", ")}` };
      }
      inputs.device = valLow;
    } else if (key === "ref" || key === "source_ref") {
      if (val && !/^[A-Za-z0-9._/+:-]{1,128}$/.test(val)) {
        return { error: `Invalid source_ref '${val}'.` };
      }
      inputs.source_ref = val;
    } else if (key === "susfs") {
      const mapped = valLow === "off" ? "none" : valLow;
      if (!["none", "latest", "stable"].includes(mapped)) {
        return { error: `Invalid SUSFS channel '${val}'. Choices: none, latest, stable` };
      }
      inputs.susfs = mapped;
    } else if (key === "kconfig" || key === "extra_kconfig") {
      if (val) kconfigParts.push(val);
    } else if (key === "tg" || key === "notify" || key === "notify_telegram") {
      inputs.notify_telegram = valLow === "false" || valLow === "0" || valLow === "no" ? "false" : "true";
    } else if (key.startsWith("config_")) {
      kconfigParts.push(tok);
    } else {
      return { error: `Unknown /preflight parameter '${key}'. Example: /preflight evolutionx susfs=latest kconfig=ntsync,bbr` };
    }
  }
  if (kconfigParts.length > 0) inputs.extra_kconfig = kconfigParts.join(", ");

  return {
    workflow: "preflight.yml",
    label: `Pre-Flight (${inputs.device} / ${inputs.kernel_source}, susfs=${inputs.susfs}${inputs.extra_kconfig ? `, kconfig=${inputs.extra_kconfig}` : ""})`,
    inputs,
  };
}

const SOURCE_KEY_TO_ROM = {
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
};

const PREFLIGHT_ALLOWED_SOURCES = new Set(["aospa-shadedark", ...AOSP_SOURCES]);

function parseTestSusfsCommand(rest) {
  const tokens = String(rest || "").trim().split(/\s+/).filter(Boolean);
  let kernel_source = "aospa-shadedark";
  let manager = "kernelsu";
  let susfs = "latest";
  let susfs_ref = "";
  let ksu_ref = "";

  const srcAliases = {
    aospa: "aospa-shadedark",
    los: "lineage",
    evox: "evolutionx",
    "evolution-x": "evolutionx",
    "pixel-os": "pixelos",
    "bianca-project": "bianca",
  };
  const mgrAliases = {
    ksu: "kernelsu",
    kernelsu: "kernelsu",
    "ksu-next": "kernelsu-next",
    ksunext: "kernelsu-next",
    next: "kernelsu-next",
    "kernelsu-next": "kernelsu-next",
    sukisu: "sukisu-nova",
    suki: "sukisu-nova",
    nova: "sukisu-nova",
    "sukisu-nova": "sukisu-nova",
    baka: "bakasu",
    bakasu: "bakasu",
    breksu: "breksu",
    bre: "breksu",
  };
  const validSources = new Set(["aospa-shadedark", ...AOSP_SOURCES, "bouquet", "melt"]);

  for (const tok of tokens) {
    const low = tok.toLowerCase();
    if (low.startsWith("susfs=")) {
      const v = low.slice(6);
      if (v !== "latest" && v !== "stable") return { error: `Invalid susfs channel '${v}'. Use latest or stable.` };
      susfs = v;
    } else if (low.startsWith("susfs_ref=") || low.startsWith("ref=")) {
      const v = tok.slice(tok.indexOf("=") + 1).trim();
      if (!/^[A-Za-z0-9_./+-]{4,64}$/.test(v)) return { error: `Invalid susfs_ref '${v}'.` };
      susfs_ref = v;
    } else if (low.startsWith("ksu_ref=") || low.startsWith("ksu=")) {
      const v = tok.slice(tok.indexOf("=") + 1).trim();
      if (!/^[A-Za-z0-9_./+-]{2,64}$/.test(v)) return { error: `Invalid ksu_ref '${v}'.` };
      ksu_ref = v;
    } else if (mgrAliases[low]) {
      manager = mgrAliases[low];
    } else if (srcAliases[low] || validSources.has(low)) {
      kernel_source = srcAliases[low] || low;
    } else {
      return { error: `Unknown /testsusfs token '${tok}'. Example: /testsusfs aospa ksu susfs=latest` };
    }
  }

  return {
    workflow: "test-susfs.yml",
    label: `SUSFS Sandbox (${kernel_source} / ${manager} / ${susfs}${susfs_ref ? ` @ ${susfs_ref.slice(0, 12)}` : ""})`,
    inputs: { kernel_source, manager, susfs, susfs_ref, ksu_ref },
  };
}

function parseMatrixCommand(rest) {
  const tok = String(rest || "").trim().toLowerCase() || "both";
  if (tok !== "both" && tok !== "latest" && tok !== "stable") {
    return { error: `Invalid /matrix channel '${tok}'. Use both, latest, or stable.` };
  }
  return {
    workflow: "compat-matrix.yml",
    label: `SUSFS Compatibility Matrix (${tok})`,
    inputs: { channel: tok },
  };
}

function helpText() {
  return [
    "Kernel Builder Bot",
    "",
    "Commands:",
    "- /build or /menu — Open interactive control menu",
    "- /presets [id] — 1-tap saved build profiles (with confirmation)",
    "- /ops [id] — Trigger maintenance workflows (updates, auto-build, cleanup, digest)",
    "- /health — Status of scheduled workflows and GitHub API rate limit",
    "- /stats [rom] — Build success rate, average durations, Image size & ccache trends",
    "- /check — On-device Termux kernel health check command (+ --doctor / --brief)",
    "- /verify <tag> [note | --clear] — Mark a build as Tested on device (accepts kb-check --brief output)",
    "- /drafts — Manage pending draft & pre-release builds (1-tap verify, promote, or delete draft)",
    "- /changelog [rom] — Live upstream commits since last release + risk level + [Build Now]",
    "- /compat <uname> — Match uname -r against compatible kernel & AOSPA LKM releases",
    "- /promote <tag> [dry] — Promote draft/beta release to stable & publish ZIP to channel",
    "- /promoteapp [tag|latest] [dry] [note] — Verify & publish signed KerneLab APK release to channel",
    "- /yank <tag> [reason] [--announce] [dry] — Pull published release back to draft & prune index",
    "- /channel — Inspect live pinned channel index slots and manage promoted posts",
    "- /news [check | dry [feed] | seed [feed] | force <feed> | mute <feed> | unmute <feed> | directory | repin | <feed>] — Automated news feeds & pinned directory",
    "- /announce <channel|news> [--silent] <message> — 2-step preview & publish announcement",
    "- /editcaption <tag> [--sync | --clear | <note>] — Edit/sync public channel caption without re-uploading",
    "- /pinindex [repin] [dry] — Refresh or re-pin the public channel Latest Releases Index",
    "- /logs [run_id] — Inspect failed jobs, steps, and errors (latest failed run if omitted)",
    "- /latest [rom] — Latest public release per ROM with ZIP link and SHA-256",
    "- /releases [rom] — Last 5 releases (per ROM or all) with 1-tap Rebuild buttons",
    "- /diff [rom | tag1 tag2] — Compare 2 releases (commits, Image size, config diff, regression alerts)",
    "- /status — Recent workflow runs with Cancel and Logs buttons",
    "- /queue — Active build queue with 1-tap cancel and stale duplicate cleanup",
    "- /rollback [rom] — 2-step fast rollback (re-post verified release or pinned rebuild)",
    "- /cancel <run_id> — Cancel a running workflow",
    "- /rebuild <tag|run_id> [susfs=...] [manager=...] [kconfig=...] [dry] — Rebuild a previous release",
    "- /dryrun [rom|all] [ksu|ksu-next|sukisu|bakasu|breksu|none] [susfs=...] [kconfig=...] — Fast patch & config check",
    "- /preflight [rom] [susfs=latest|stable|none] [kconfig=...] [ref=...] — Fast ~20s pre-flight patch & Kconfig guard",
    "- /testsusfs [rom] [manager] [susfs=latest|stable] [susfs_ref=<sha>] [ksu_ref=<sha>] — Fast ~60s SUSFS patch sandbox",
    "- /matrix [both|latest|stable] — Fast ROM x Manager x SUSFS compatibility matrix",
    "- /id — Show your numeric Telegram User ID (for TELEGRAM_ADMIN_CHAT_ID)",
    "",
    "Quick dispatch:",
    "- /aospa [ksu|ksu-next|sukisu|bakasu|breksu] [susfs=stable] [nomount=stable] [droidspaces] [lto=full] [scope=image-only] [kconfig=ntsync,mglru] [tweaks] [nohash] [draft]",
    "- /lkm [ksu|ksu-next|sukisu|bakasu|kowx|nomount-only|all] [branch=calcite|beryl|vauxite] [nomount=true|false] [ref=<sha|uname>] [draft]",
    "- /aosp <rom> [same options as /aospa]",
    `  ROMs: ${AOSP_SOURCES.join(", ")}`,
    "- /melt [susfs=stable] [kconfig=ntsync] [nohash] [draft]",
    "- /bouquet [susfs=stable] [kconfig=ntsync] [nohash] [draft]",
    "",
    "KerneLab Pro licensing:",
    "- /genkey [note] [max_devices=2] — Generate a new KLAB Pro license key",
    "- /signkey <device_hash_64hex> [note] — Create key + signed offline KLAB1 token",
    "- /keyinfo <key> — Inspect key status, note, bound devices, and revocation",
    "- /resetkey <key> — Clear bound devices so buyer can move license to a new phone",
    "- /revokekey <key> [reason] — Revoke a license key with timestamp and reason",
    "- /listkeys — Summary of total/active/bound/revoked keys and latest 15 entries",
  ].join("\n");
}

const BUILD_WORKFLOW_NAMES = new Set([
  "Build Kernel AOSPA",
  "Build AOSPA LKM",
  "Build Kernel AOSP",
  "Build Kernel Custom",
  "Build Kernel Bouquet / Melt",
  "Smart Auto-Build",
  "Fast Dry-Run (Patch & Config Check)",
  "Reproduce Build",
  "Auto-Retry Watcher",
]);

export const HEALTH_WORKFLOW_NAMES = [
  "Smart Auto-Build",
  "Check SUSFS Stable Updates",
  "Weekly Upstream Digest",
  "Telegram News Feed",
  "State Backup & Restore",
  "Cleanup runs & stale caches",
  "Deploy Telegram Bot",
  "Validate Builder",
];

const STATS_WORKFLOW_NAMES = new Set([
  "Build Kernel AOSPA",
  "Build AOSPA LKM",
  "Build Kernel AOSP",
  "Build Kernel Bouquet / Melt",
  "Build Kernel Custom",
  "Smart Auto-Build",
  "Reproduce Build",
]);

const releasesDiff = createReleasesDiff({
  sourceKeyToRom: SOURCE_KEY_TO_ROM,
});
const {
  summarizeLatestReleases,
  summarizeRomReleases,
  selectReleasesForDiff,
  formatReleaseDiff,
  summarizeDraftReleases,
} = releasesDiff;

const opsHealth = createOpsHealth({
  buildWorkflowNames: BUILD_WORKFLOW_NAMES,
  healthWorkflowNames: HEALTH_WORKFLOW_NAMES,
  statsWorkflowNames: STATS_WORKFLOW_NAMES,
  sourceKeyToRom: SOURCE_KEY_TO_ROM,
  classifyReleaseRom: releasesDiff.classifyReleaseRom,
});
const {
  summarizeHealth,
  summarizeBuildStats,
  summarizeRollbackCandidates,
} = opsHealth;

const changelog = createChangelog({
  aospSources: AOSP_SOURCES,
  lkmBranches: LKM_BRANCHES,
  preflightAllowedSources: PREFLIGHT_ALLOWED_SOURCES,
  defaultState,
  encodeState,
  sourceKeyToRom: SOURCE_KEY_TO_ROM,
  classifyReleaseRom: releasesDiff.classifyReleaseRom,
});
const {
  parseChangelogTarget,
  extractBaselineFromReleases,
  formatUpstreamChangelog,
} = changelog;

const { handleScheduledCron } = createCron({
  parseTokenExpiryHeader,
});

const licenseManager = createLicenseManager();

export {
  verifyWebhookSecret,
  getAllowedUserIds,
  isAllowedUser,
  repoFromEnv,
  telegramRepoFromEnv,
  telegramRefFromEnv,
  workflowTargetRepo,
  tgApi,
  isProtectedInternalTag,
  OPS_ACTIONS,
  getOpsAction,
  renderOpsMenu,
  renderOpsConfirm,
  parseTokenExpiryHeader,
  summarizeHealth,
  summarizeRunLogs,
  renderCheckCommandMessage,
  summarizeBuildStats,
  findStaleDuplicateRuns,
  summarizeQueueRuns,
  isValidRollbackTag,
  summarizeRollbackCandidates,
  renderRollbackConfirm,
  summarizeLatestReleases,
  summarizeRomReleases,
  parseAuditMarker,
  parseDiffCommand,
  selectReleasesForDiff,
  formatReleaseDiff,
  parseCompatUname,
  renderCompatMessage,
  sanitizeVerifiedNote,
  parseVerifiedStamp,
  parseVerifyCommand,
  upsertVerifiedStamp,
  summarizeDraftReleases,
  parseChannelStateFromReleases,
  summarizeChannelState,
  summarizeChannelTag,
  parseNewsStateFromReleases,
  parseNewsCommand,
  parseAnnounceCommand,
  renderAnnounceConfirm,
  extractAnnounceFromPreviewMessage,
  parseYankCommand,
  renderYankConfirm,
  extractYankFromPreviewMessage,
  summarizeNewsState,
  parseEditCaptionCommand,
  parsePinIndexCommand,
  parsePromoteAppCommand,
  parsePromoteCommand,
  UPSTREAM_HIGH_RISK_PREFIXES,
  UPSTREAM_MEDIUM_RISK_PREFIXES,
  assessUpstreamChangedFiles,
  parseChangelogTarget,
  extractBaselineFromReleases,
  renderChangelogPicker,
  formatUpstreamChangelog,
  handleScheduledCron,
  createLicenseManager,
  DEFAULT_LICENSE_REPO,
  DEFAULT_CONTACT_LABEL,
  DEFAULT_PURCHASE_URL,
  DEFAULT_MAX_DEVICES,
  LICENSE_COMMANDS,
  licenseRepoFromEnv,
  normalizeLicenseKey,
  normalizeDeviceHash,
  maskLicenseKey,
  generateLicenseKey,
  base64UrlEncode,
  extractLicenseKeyFromToken,
  parseEd25519PrivateKeyToPkcs8,
  buildCanonicalPayload,
  signLicenseToken,
  getLicenseConfig,
  parseGenKeyCommand,
  parseSignKeyCommand,
  parseKeyArgCommand,
  parseRevokeKeyCommand,
};

const { handleMessage, handleCallback } = createHandlers({
  LKM_BRANCHES,
  LKM_VARIANTS,
  BUILD_PRESETS,
  PREFLIGHT_ALLOWED_SOURCES,
  opsHealth,
  releasesDiff,
  changelog,
  licenseManager,
  getBuildPreset,
  renderPresetsMenu,
  renderPresetConfirm,
  encodeState,
  decodeState,
  applyStateAction,
  buildWorkflowPayload,
  renderRootMenu,
  renderMenu,
  parseQuickCommand,
  parseLkmCommand,
  parseRebuildCommand,
  parseDryRunCommand,
  parsePreflightCommand,
  parseTestSusfsCommand,
  parseMatrixCommand,
  helpText,
});

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const pathname = url.pathname.replace(/\/+$/, "") || "/";
    if (pathname === "/api/license" || pathname.startsWith("/api/license/")) {
      return licenseManager.handleLicenseApiRequest(request, env);
    }
    if (request.method === "GET") {
      return new Response("kernel-builder telegram bot ok", { status: 200 });
    }
    if (request.method !== "POST") {
      return new Response("Method Not Allowed", { status: 405 });
    }
    if (!(await verifyWebhookSecret(request, env))) {
      return new Response("Unauthorized", { status: 401 });
    }

    let update;
    try {
      update = await request.json();
    } catch {
      return new Response("Bad Request", { status: 400 });
    }

    try {
      if (update && update.message) {
        await handleMessage(update.message, env);
      } else if (update && update.callback_query) {
        await handleCallback(update.callback_query, env);
      }
    } catch (err) {
      console.error("Worker error:", sanitizeError(err, env));
    }

    return new Response("ok", { status: 200 });
  },

  async scheduled(event, env, ctx) {
    const task = handleScheduledCron(event, env).catch((err) => {
      console.error("Scheduled cron error:", sanitizeError(err, env));
    });
    if (ctx && typeof ctx.waitUntil === "function") {
      ctx.waitUntil(task);
    } else {
      await task;
    }
  },
};
