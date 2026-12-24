/**
 * Operations menu, health checks, log diagnostics, build stats, run queue, rollback, and status views.
 */

import {
  ACTIVE_RUN_STATUSES,
  escapeHtml,
  fetchGitHubPublicFallback,
  fmtDuration,
  fmtDurationSec,
  fmtMiB,
  fmtSignedMiB,
  ghFetch,
  isProtectedInternalTag,
  repoFromEnv,
  telegramRepoFromEnv,
  statusIcon,
} from "./core.js";
import {
  DEFAULT_SOURCE_KEY_TO_ROM,
  RELEASE_ROM_ORDER,
  classifyReleaseRom,
  parseAuditMarker,
} from "./releases_diff.js";

const DEFAULT_BUILD_WORKFLOW_NAMES = new Set([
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

const DEFAULT_HEALTH_WORKFLOW_NAMES = Object.freeze([
  "Smart Auto-Build",
  "Check SUSFS Stable Updates",
  "Weekly Upstream Digest",
  "Telegram News Feed",
  "State Backup & Restore",
  "Cleanup runs & stale caches",
  "Deploy Telegram Bot",
  "Validate Builder",
]);

const DEFAULT_STATS_WORKFLOW_NAMES = new Set([
  "Build Kernel AOSPA",
  "Build AOSPA LKM",
  "Build Kernel AOSP",
  "Build Kernel Custom",
  "Build Kernel Bouquet / Melt",
  "Smart Auto-Build",
  "Reproduce Build",
]);

export const OPS_ACTIONS = [
  {
    id: "check-updates",
    label: "Check Updates",
    summary: "Check SUSFS commits, upstream kernels, toolchains, and patch conflicts",
    workflow: "check-updates.yml",
    inputs: {
      notify_always: "true",
      create_pr: "true",
      check_upstream: "true",
      check_patches: "true",
    },
  },
  {
    id: "auto-build",
    label: "Smart Auto-Build",
    summary: "Run Smart Auto-Build check for AOSPA (draft release, skip if unchanged)",
    workflow: "auto-build.yml",
    inputs: {
      device: "marble",
      kernel_source: "aospa-shadedark",
      manager: "kernelsu-next",
      susfs: "stable",
      nomount: "none",
      droidspaces: "false",
      extra_kconfig: "",
      lto: "thin",
      uname_hash: "true",
      build_boot_img: "false",
      post_boot_tweaks: "false",
      publish_release: "false",
      force_build: "false",
    },
  },
  {
    id: "cleanup-dry",
    label: "Cleanup (Dry-Run)",
    summary: "Preview old workflow runs and stale ccache entries without deleting",
    workflow: "cleanup.yml",
    inputs: {
      keep_latest: "0",
      dry_run: "true",
      prune_ccache: "true",
    },
  },
  {
    id: "cleanup",
    label: "Cleanup Runs",
    summary: "Delete finished workflow runs and prune stale ccache entries",
    workflow: "cleanup.yml",
    inputs: {
      keep_latest: "0",
      dry_run: "false",
      prune_ccache: "true",
    },
  },
  {
    id: "clean-releases-dry",
    label: "Clean Rel (Dry-Run)",
    summary: "Preview deleting old releases while keeping latest per ROM & melt-seed",
    workflow: "clean-releases.yml",
    inputs: {
      mode: "per-source",
      keep_count: "1",
      include_drafts: "false",
      keep_tags: "false",
      extra_protected_tags: "",
      dry_run: "true",
    },
  },
  {
    id: "clean-releases",
    label: "Clean Rel (Latest/ROM)",
    summary: "Delete old releases & tags, keeping only latest per ROM/source & melt-seed",
    workflow: "clean-releases.yml",
    inputs: {
      mode: "per-source",
      keep_count: "1",
      include_drafts: "false",
      keep_tags: "false",
      extra_protected_tags: "",
      dry_run: "false",
    },
  },
  {
    id: "clean-releases-global",
    label: "Clean Rel (1 Latest)",
    summary: "Delete ALL old releases & tags except 1 global Latest release & melt-seed",
    workflow: "clean-releases.yml",
    inputs: {
      mode: "global-latest",
      keep_count: "1",
      include_drafts: "false",
      keep_tags: "false",
      extra_protected_tags: "",
      dry_run: "false",
    },
  },
  {
    id: "digest-admin",
    label: "Digest (Admin)",
    summary: "Send 7-day upstream digest to private admin chat only",
    workflow: "weekly-digest.yml",
    inputs: {
      days: "7",
      target: "admin",
      dry_run: "false",
    },
  },
  {
    id: "digest-channel",
    label: "Digest (Channel)",
    summary: "Publish 7-day upstream digest to public Telegram channel",
    workflow: "weekly-digest.yml",
    inputs: {
      days: "7",
      target: "channel",
      dry_run: "false",
    },
  },
  {
    id: "channel-refresh-index",
    label: "Channel Refresh Index",
    summary: "Rebuild and update the live pinned Latest Releases Index in place",
    workflow: "channel-manager.yml",
    inputs: {
      action: "refresh-index",
      tag: "",
      note: "",
      clear_note: "false",
      slot: "",
      dry_run: "false",
    },
  },
  {
    id: "channel-repin-index",
    label: "Channel Re-Pin Index",
    summary: "Refresh and re-pin the Latest Releases Index message in the public channel",
    workflow: "channel-manager.yml",
    inputs: {
      action: "repin-index",
      tag: "",
      note: "",
      clear_note: "false",
      slot: "",
      dry_run: "false",
    },
  },
  {
    id: "preflight",
    label: "Pre-Flight Guard",
    summary: "Fast ~20s patch, SUSFS & Kconfig conflict check (evolutionx)",
    workflow: "preflight.yml",
    inputs: {
      device: "marble",
      kernel_source: "evolutionx",
      source_ref: "",
      susfs: "latest",
      extra_kconfig: "",
      notify_telegram: "true",
    },
  },
  {
    id: "news-check",
    label: "News Check",
    summary: "Poll curated news feeds and publish new updates to Telegram news channel",
    workflow: "news-feed.yml",
    inputs: {
      action: "poll",
      feed_id: "",
      dry_run: "false",
      force_post: "false",
      seed_only: "false",
    },
  },
  {
    id: "news-dry",
    label: "News (Dry-Run)",
    summary: "Preview upstream news feed items in Step Summary without posting",
    workflow: "news-feed.yml",
    inputs: {
      action: "poll",
      feed_id: "",
      dry_run: "true",
      force_post: "false",
      seed_only: "false",
    },
  },
  {
    id: "news-directory",
    label: "News Directory",
    summary: "Refresh and sync pinned Latest APK & Tools Directory in channel",
    workflow: "news-feed.yml",
    inputs: {
      action: "refresh-directory",
      feed_id: "",
      dry_run: "false",
      force_post: "false",
      seed_only: "false",
    },
  },
  {
    id: "state-backup",
    label: "State Backup",
    summary: "Export internal draft state (telegram-channel-state) with SHA-256",
    workflow: "state-backup.yml",
    inputs: {
      action: "backup",
      backup_run_id: "",
      scope: "channel",
      dry_run: "false",
    },
  },
];

export function getOpsAction(id) {
  const key = String(id || "").trim().toLowerCase();
  return OPS_ACTIONS.find((op) => op.id === key) || null;
}

export function renderOpsMenu() {
  const lines = ["Maintenance Operations", ""];
  for (const op of OPS_ACTIONS) {
    lines.push(`- ${op.id}: ${op.summary}`);
  }
  const rows = [];
  for (let i = 0; i < OPS_ACTIONS.length; i += 2) {
    rows.push(
      OPS_ACTIONS.slice(i, i + 2).map((op) => ({
        text: op.label,
        callback_data: `ops:ask:${op.id}`,
      }))
    );
  }
  rows.push([
    { text: "Health", callback_data: "health:refresh" },
    { text: "Menu", callback_data: "menu:root" },
  ]);
  return {
    text: lines.join("\n"),
    reply_markup: { inline_keyboard: rows },
  };
}

export function renderOpsConfirm(opId) {
  const op = getOpsAction(opId);
  if (!op) return null;
  const activeInputs = Object.entries(op.inputs)
    .filter(([, val]) => val !== "")
    .map(([key, val]) => `${key}=${val}`);
  return {
    text: [
      `Confirm Operation: ${op.label}`,
      `Workflow: ${op.workflow}`,
      `Action: ${op.summary}`,
      `Inputs: ${activeInputs.join(", ")}`,
    ].join("\n"),
    reply_markup: {
      inline_keyboard: [
        [
          { text: "Confirm & Run", callback_data: `ops:go:${op.id}` },
          { text: "Back", callback_data: "ops:list" },
        ],
        [{ text: "Menu", callback_data: "menu:root" }],
      ],
    },
  };
}

function healthStatusTag(run) {
  if (!run) return "NONE";
  if (run.status === "in_progress") return "RUNNING";
  if (run.status === "queued" || run.status === "waiting" || run.status === "pending") return "QUEUED";
  if (run.conclusion === "success") return "OK";
  if (run.conclusion === "failure") return "FAIL";
  if (run.conclusion === "cancelled") return "CANCELLED";
  return String(run.conclusion || run.status || "UNKNOWN").toUpperCase();
}

export function parseTokenExpiryHeader(rawHeader, nowMs = Date.now()) {
  const raw = String(rawHeader || "").trim();
  if (!raw) return null;
  let norm = raw;
  const ghMatch = raw.match(/^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})\s*UTC$/i);
  if (ghMatch) {
    norm = `${ghMatch[1]}T${ghMatch[2]}Z`;
  }
  const ts = Date.parse(norm);
  if (!Number.isFinite(ts)) return null;
  const daysLeft = Math.floor((ts - nowMs) / 86400000);
  const status = daysLeft < 0 ? "expired" : daysLeft <= 14 ? "expiring" : "ok";
  return {
    raw,
    isoDate: new Date(ts).toISOString().slice(0, 10),
    daysLeft,
    status,
  };
}

function runTimestampMs(run) {
  if (!run) return 0;
  const created = Date.parse(String(run.created_at || ""));
  if (Number.isFinite(created)) return created;
  const updated = Date.parse(String(run.updated_at || ""));
  if (Number.isFinite(updated)) return updated;
  return 0;
}

export function summarizeHealth(runs, rateLimit, repo, tokenExpiry = null, opts = {}) {
  const healthList =
    opts && Array.isArray(opts.healthWorkflowNames)
      ? opts.healthWorkflowNames
      : DEFAULT_HEALTH_WORKFLOW_NAMES;
  const list = Array.isArray(runs) ? runs : [];
  const latestByName = new Map();
  for (const run of list) {
    if (!run || !run.name) continue;
    const prev = latestByName.get(run.name);
    if (!prev) {
      latestByName.set(run.name, run);
      continue;
    }
    const curTs = runTimestampMs(run);
    const prevTs = runTimestampMs(prev);
    if (curTs > prevTs || (curTs === prevTs && Number(run.id || 0) > Number(prev.id || 0))) {
      latestByName.set(run.name, run);
    }
  }
  const lines = [`<b>System Health</b> (${escapeHtml(repo)})`, ""];
  for (const wfName of healthList) {
    const run = latestByName.get(wfName);
    const tag = healthStatusTag(run);
    if (run) {
      const when = String(run.updated_at || run.created_at || "").replace("T", " ").slice(0, 16) || "-";
      lines.push(`- <b>${escapeHtml(wfName)}</b>: <code>${escapeHtml(tag)}</code> (#${escapeHtml(run.run_number)}, ${escapeHtml(when)} UTC)`);
    } else {
      lines.push(`- <b>${escapeHtml(wfName)}</b>: <code>NONE</code>`);
    }
  }
  const core = rateLimit && rateLimit.resources && rateLimit.resources.core ? rateLimit.resources.core : null;
  lines.push("");
  if (core && typeof core.remaining === "number" && typeof core.limit === "number") {
    const resetUtc = core.reset ? new Date(core.reset * 1000).toISOString().slice(11, 16) + " UTC" : "-";
    lines.push(`GitHub API Core: <code>${core.remaining}/${core.limit}</code> (resets ${escapeHtml(resetUtc)})`);
  } else {
    lines.push("GitHub API Core: unavailable");
  }
  if (opts && opts.telegramRepoError) {
    const tgLabel = opts.telegramRepo || "TELEGRAM_REPO";
    lines.push(`Telegram Repo (<code>${escapeHtml(tgLabel)}</code>): <code>${escapeHtml(opts.telegramRepoError)}</code>`);
  }
  if (tokenExpiry && tokenExpiry.isoDate) {
    const tag =
      tokenExpiry.status === "expired"
        ? `EXPIRED (${tokenExpiry.isoDate})`
        : tokenExpiry.status === "expiring"
          ? `EXPIRING in ${tokenExpiry.daysLeft}d (${tokenExpiry.isoDate})`
          : `${tokenExpiry.daysLeft}d left (${tokenExpiry.isoDate})`;
    lines.push(`GH_TOKEN Expiry: <code>${escapeHtml(tag)}</code>`);
  }
  return {
    text: lines.join("\n"),
    parse_mode: "HTML",
    reply_markup: {
      inline_keyboard: [
        [
          { text: "Refresh", callback_data: "health:refresh" },
          { text: "Ops", callback_data: "ops:list" },
          { text: "Menu", callback_data: "menu:root" },
        ],
      ],
    },
  };
}

const TELEGRAM_HEALTH_WORKFLOW_FILES = Object.freeze([
  "deploy-bot.yml",
  "news-feed.yml",
  "promote-kernelab.yml",
]);

export async function renderHealthMessage(env, opts = {}) {
  const repo = repoFromEnv(env);
  const tgRepo = telegramRepoFromEnv(env);
  const queryTgRepo = tgRepo !== repo;
  const [runsRes, rateRes, tgRunsRes, ...tgWfResults] = await Promise.all([
    ghFetch(env, `/repos/${repo}/actions/runs?per_page=50`),
    ghFetch(env, "/rate_limit").catch(() => null),
    queryTgRepo ? ghFetch(env, `/repos/${tgRepo}/actions/runs?per_page=15`).catch(() => null) : Promise.resolve(null),
    ...(queryTgRepo
      ? TELEGRAM_HEALTH_WORKFLOW_FILES.map((wf) =>
          ghFetch(env, `/repos/${tgRepo}/actions/workflows/${encodeURIComponent(wf)}/runs?per_page=1`).catch(() => null)
        )
      : []),
  ]);
  if (!runsRes.ok) {
    return {
      text: `Failed to fetch workflow health (HTTP ${runsRes.status}).`,
      reply_markup: {
        inline_keyboard: [[{ text: "Retry", callback_data: "health:refresh" }]],
      },
    };
  }
  const expHdr =
    (runsRes.headers && runsRes.headers.get("github-authentication-token-expiration")) ||
    (rateRes && rateRes.headers && rateRes.headers.get("github-authentication-token-expiration")) ||
    "";
  const tokenExpiry = parseTokenExpiryHeader(expHdr);
  const runsData = await runsRes.json();
  const tgRunsData = tgRunsRes && tgRunsRes.ok ? await tgRunsRes.json().catch(() => null) : null;
  const tgWfRuns = [];
  let telegramRepoError = "";

  if (queryTgRepo) {
    if (!tgRunsRes) {
      telegramRepoError = "fetch failed";
    } else if (!tgRunsRes.ok) {
      telegramRepoError = `HTTP ${tgRunsRes.status}`;
    }
    for (let i = 0; i < tgWfResults.length; i += 1) {
      const wfRes = tgWfResults[i];
      const wfFile = TELEGRAM_HEALTH_WORKFLOW_FILES[i];
      if (wfRes && wfRes.ok) {
        const wfData = await wfRes.json().catch(() => null);
        if (Array.isArray(wfData && wfData.workflow_runs)) {
          tgWfRuns.push(...wfData.workflow_runs);
        }
      } else if (!telegramRepoError && wfFile !== "promote-kernelab.yml") {
        telegramRepoError = wfRes ? `HTTP ${wfRes.status} (${wfFile})` : `fetch failed (${wfFile})`;
      }
    }
  }

  const combinedRuns = [
    ...(Array.isArray(runsData && runsData.workflow_runs) ? runsData.workflow_runs : []),
    ...(Array.isArray(tgRunsData && tgRunsData.workflow_runs) ? tgRunsData.workflow_runs : []),
    ...tgWfRuns,
  ];
  const rateData = rateRes && rateRes.ok ? await rateRes.json().catch(() => null) : null;
  const summaryOpts = telegramRepoError
    ? { ...opts, telegramRepo: tgRepo, telegramRepoError }
    : opts;
  return summarizeHealth(combinedRuns, rateData, repo, tokenExpiry, summaryOpts);
}

export function summarizeRunLogs(run, jobs, annotationsByJobId, repo) {
  const runUrl = String((run && run.html_url) || `https://github.com/${repo}/actions/runs/${run && run.id ? run.id : ""}`);
  const state = run && run.status === "completed" ? (run.conclusion || "completed") : ((run && run.status) || "unknown");
  const when = String((run && (run.updated_at || run.created_at)) || "").replace("T", " ").slice(0, 16) || "-";
  const lines = [
    `<b>Run Diagnostics</b> — <a href="${escapeHtml(runUrl)}">${escapeHtml((run && run.name) || "Workflow")} #${escapeHtml((run && run.run_number) || "?")}</a>`,
    `Run ID: <code>${escapeHtml(run && run.id)}</code> | State: <code>${escapeHtml(state)}</code> | ${escapeHtml(when)} UTC`,
    "",
  ];

  const jobList = Array.isArray(jobs) ? jobs : [];
  const failedJobs = jobList.filter((j) => j && (j.conclusion === "failure" || j.conclusion === "timed_out"));

  if (jobList.length === 0) {
    lines.push("No job details available for this run.");
  } else if (failedJobs.length === 0) {
    lines.push("No failed jobs in this run:");
    for (const j of jobList.slice(0, 8)) {
      const dur = fmtDuration(j.started_at, j.completed_at);
      const durText = dur ? ` (${dur})` : "";
      lines.push(`- ${escapeHtml(j.name)}: <code>${escapeHtml(j.conclusion || j.status || "unknown")}</code>${escapeHtml(durText)}`);
    }
  } else {
    for (const job of failedJobs.slice(0, 4)) {
      const dur = fmtDuration(job.started_at, job.completed_at);
      const durText = dur ? ` (${dur})` : "";
      lines.push(`<b>Job: ${escapeHtml(job.name)}</b> — <code>${escapeHtml(job.conclusion)}</code>${escapeHtml(durText)}`);
      const steps = Array.isArray(job.steps) ? job.steps : [];
      const badSteps = steps.filter((s) => s && (s.conclusion === "failure" || s.conclusion === "timed_out"));
      if (badSteps.length > 0) {
        for (const st of badSteps.slice(0, 3)) {
          lines.push(`  Step #${escapeHtml(st.number)}: ${escapeHtml(st.name)}`);
        }
      } else {
        lines.push("  Failed step not reported by API.");
      }

      const anns = (annotationsByJobId && annotationsByJobId[String(job.id)]) || [];
      const failAnns = anns.filter((a) => a && a.message && a.annotation_level === "failure");
      const nonExit = failAnns.filter((a) => !/^Process completed with exit code \d+\.?$/i.test(String(a.message).trim()));
      const picked = (nonExit.length > 0 ? nonExit : failAnns).slice(0, 3);
      for (const ann of picked) {
        const msg = String(ann.message).replace(/\s+/g, " ").trim().slice(0, 220);
        lines.push(`  Error: <code>${escapeHtml(msg)}</code>`);
      }
      lines.push("");
    }
    if (failedJobs.length > 4) {
      lines.push(`...and ${failedJobs.length - 4} more failed job(s).`);
    }
  }

  const joined = lines.join("\n").trim();
  let text = joined;
  if (joined.length > 3900) {
    const kept = [];
    let used = 0;
    for (const ln of lines) {
      const cost = ln.length + (kept.length > 0 ? 1 : 0);
      if (used + cost > 3860) break;
      kept.push(ln);
      used += cost;
    }
    if (kept.length === 0) {
      kept.push(escapeHtml(String(run.name || "Workflow Run").slice(0, 120)));
    }
    kept.push("...(truncated)");
    text = kept.join("\n");
  }

  return {
    text,
    parse_mode: "HTML",
    reply_markup: {
      inline_keyboard: [
        [
          { text: "Refresh", callback_data: `logs:${run.id}` },
          { text: "Open Run", url: runUrl },
        ],
        [
          { text: "Status", callback_data: "status:refresh" },
          { text: "Menu", callback_data: "menu:root" },
        ],
      ],
    },
  };
}

export async function renderLogsMessage(env, runIdArg = "") {
  const repo = repoFromEnv(env);
  const cleanId = String(runIdArg || "").trim();
  let run = null;

  if (cleanId) {
    if (!/^\d+$/.test(cleanId)) {
      return { text: "Format: /logs [run_id] (numeric run ID, or omit to inspect the latest failed run)." };
    }
    const runRes = await ghFetch(env, `/repos/${repo}/actions/runs/${encodeURIComponent(cleanId)}`);
    if (!runRes.ok) {
      return { text: `Failed to fetch run #${cleanId} (HTTP ${runRes.status}).` };
    }
    run = await runRes.json();
  } else {
    const listRes = await ghFetch(env, `/repos/${repo}/actions/runs?per_page=30&status=completed`);
    if (!listRes.ok) {
      return { text: `Failed to fetch recent workflow runs (HTTP ${listRes.status}).` };
    }
    const listData = await listRes.json();
    const allRuns = Array.isArray(listData.workflow_runs) ? listData.workflow_runs : [];
    run = allRuns.find((r) => r && (r.conclusion === "failure" || r.conclusion === "timed_out")) || null;
    if (!run) {
      return {
        text: `No recent failed workflow runs found in ${repo}.`,
        reply_markup: {
          inline_keyboard: [
            [
              { text: "Status", callback_data: "status:refresh" },
              { text: "Menu", callback_data: "menu:root" },
            ],
          ],
        },
      };
    }
  }

  const jobsRes = await ghFetch(env, `/repos/${repo}/actions/runs/${encodeURIComponent(run.id)}/jobs?per_page=50`);
  if (!jobsRes.ok) {
    return { text: `Failed to fetch jobs for run #${run.id} (HTTP ${jobsRes.status}).` };
  }
  const jobsData = await jobsRes.json();
  const jobs = Array.isArray(jobsData.jobs) ? jobsData.jobs : [];
  const failedJobs = jobs.filter((j) => j && (j.conclusion === "failure" || j.conclusion === "timed_out")).slice(0, 3);

  const annotationsByJobId = {};
  if (failedJobs.length > 0) {
    await Promise.all(
      failedJobs.map(async (job) => {
        try {
          const annRes = await ghFetch(env, `/repos/${repo}/check-runs/${encodeURIComponent(job.id)}/annotations?per_page=20`);
          if (annRes.ok) {
            const anns = await annRes.json();
            if (Array.isArray(anns)) annotationsByJobId[String(job.id)] = anns;
          }
        } catch {
          // Optional: Checks permission may not be granted on the PAT.
        }
      })
    );
  }

  return summarizeRunLogs(run, jobs, annotationsByJobId, repo);
}

const STATS_QUICK_FILTERS = [
  { key: "", label: "All" },
  { key: "aospa", label: "AOSPA" },
  { key: "lkm", label: "AOSPA LKM" },
  { key: "melt", label: "Melt" },
];

function matchesStatsWorkflowFilter(wfName, filterLow) {
  if (!filterLow) return true;
  const low = String(wfName || "").toLowerCase();
  if (filterLow === "lkm" || filterLow === "aospa-lkm") return low === "build aospa lkm";
  if (filterLow === "aospa" || filterLow === "aospa-shadedark") return low === "build kernel aospa";
  if (filterLow === "melt" || filterLow === "glow" || filterLow === "bouquet") return low === "build kernel bouquet / melt";
  if (
    filterLow === "aosp" ||
    filterLow === "evox" ||
    filterLow === "evolutionx" ||
    filterLow === "evolution-x" ||
    filterLow === "pixelos" ||
    filterLow === "bianca" ||
    filterLow === "bianca-project" ||
    filterLow === "los" ||
    filterLow === "lineage" ||
    filterLow === "crdroid" ||
    filterLow === "infinityx" ||
    filterLow === "lunaris"
  ) {
    return low === "build kernel aosp";
  }
  if (filterLow === "auto" || filterLow === "auto-build") return low === "smart auto-build";
  if (filterLow === "custom") return low === "build kernel custom";
  if (filterLow === "reproduce" || filterLow === "rebuild") return low === "reproduce build";
  return low.includes(filterLow);
}

export function renderCheckCommandMessage() {
  const oneliner = [
    "su -c '",
    "uname -a;",
    "ls -l /dev/ntsync 2>&1;",
    "cat /sys/kernel/mm/lru_gen/enabled /sys/kernel/mm/lru_gen/min_ttl_ms 2>&1;",
    "cat /proc/sys/net/ipv4/tcp_congestion_control 2>&1;",
    "cat /sys/block/zram0/comp_algorithm 2>&1;",
    "dmesg | grep -iE \"disagrees about version|Invalid module format|unknown symbol\" | head -n 10",
    "'",
  ].join(" ");
  const lines = [
    "<b>On-Device Kernel Health Check</b>",
    "",
    "If you flashed a recent ZIP from this builder (installed automatically):",
    "<pre>su -c 'sh /sdcard/marble-kernel-backup/kb-check.sh'</pre>",
    "",
    "Safe auto-fix mode (service.d perms, orphan ntsync.sh, /dev/ntsync perms):",
    "<pre>su -c 'sh /sdcard/marble-kernel-backup/kb-check.sh --doctor'</pre>",
    "",
    "Compact report for /verify:",
    "<pre>su -c 'sh /sdcard/marble-kernel-backup/kb-check.sh --brief'</pre>",
    "",
    "Quick read-only Termux one-liner (any kernel):",
    `<pre>${escapeHtml(oneliner)}</pre>`,
  ];
  return {
    text: lines.join("\n"),
    parse_mode: "HTML",
    reply_markup: {
      inline_keyboard: [[{ text: "Menu", callback_data: "menu:root" }]],
    },
  };
}

export function summarizeBuildStats(runs, releases, repo, filterQuery = "", opts = {}) {
  const statsSet =
    opts && opts.statsWorkflowNames instanceof Set
      ? opts.statsWorkflowNames
      : DEFAULT_STATS_WORKFLOW_NAMES;
  const sourceMap = (opts && opts.sourceKeyToRom) || DEFAULT_SOURCE_KEY_TO_ROM;
  const classifyRom = (opts && opts.classifyReleaseRom) || ((r) => classifyReleaseRom(r, sourceMap));
  const filterLow = String(filterQuery || "").trim().toLowerCase();
  const cleanFilter = filterLow.replace(/\s+/g, "-").replace(/[^a-z0-9._-]/g, "").slice(0, 32);
  const runList = Array.isArray(runs) ? runs : [];
  const relList = Array.isArray(releases) ? releases : [];

  const groups = new Map();
  let totalCompleted = 0;
  let totalOk = 0;
  let totalFail = 0;
  let totalCancel = 0;

  for (const run of runList) {
    if (!run || run.status !== "completed") continue;
    const name = String(run.name || "").trim();
    if (!statsSet.has(name)) continue;
    if (!matchesStatsWorkflowFilter(name, filterLow)) continue;
    if (!groups.has(name)) {
      groups.set(name, { ok: 0, fail: 0, cancel: 0, durations: [] });
    }
    const g = groups.get(name);
    totalCompleted += 1;
    if (run.conclusion === "success") {
      g.ok += 1;
      totalOk += 1;
    } else if (run.conclusion === "cancelled" || run.conclusion === "skipped") {
      g.cancel += 1;
      totalCancel += 1;
    } else {
      g.fail += 1;
      totalFail += 1;
    }
    const tStart = Date.parse(String(run.run_started_at || run.created_at || ""));
    const tEnd = Date.parse(String(run.updated_at || ""));
    if (Number.isFinite(tStart) && Number.isFinite(tEnd)) {
      const sec = Math.round((tEnd - tStart) / 1000);
      if (sec >= 5 && sec <= 21600) {
        g.durations.push(sec);
      }
    }
  }

  const mappedRomFilter = sourceMap[filterLow] || "";
  const relsByRom = new Map();
  for (const rel of relList) {
    if (!rel || rel.draft) continue;
    if (isProtectedInternalTag(rel.tag_name)) continue;
    const rom = classifyRom(rel);
    if (filterLow) {
      const romMatch = mappedRomFilter ? rom === mappedRomFilter : rom.toLowerCase().includes(filterLow);
      if (!romMatch) continue;
    }
    const audit = parseAuditMarker(rel.body);
    if (!audit || !Array.isArray(audit.entries) || audit.entries.length === 0) continue;
    if (!relsByRom.has(rom)) relsByRom.set(rom, []);
    relsByRom.get(rom).push({ rel, audit });
  }

  const heading = filterLow ? `Build Stats — ${filterLow}` : "Build Stats";
  const lines = [`<b>${escapeHtml(heading)}</b> (${escapeHtml(repo)})`];

  if (totalCompleted === 0 && relsByRom.size === 0) {
    lines.push("");
    lines.push(
      filterLow
        ? `No completed build runs or audited releases found for filter <code>${escapeHtml(filterLow)}</code>.`
        : "No completed build runs or audited releases found yet."
    );
  } else {
    if (totalCompleted > 0) {
      const denom = totalOk + totalFail;
      const rateText = denom > 0 ? `${Math.round((totalOk / denom) * 100)}%` : "n/a";
      lines.push("");
      lines.push(
        `<b>Workflow Runs</b> (${totalCompleted} completed | ${totalOk} ok, ${totalFail} fail, ${totalCancel} cancel | Rate: ${rateText})`
      );
      const sorted = [...groups.entries()].sort(
        (a, b) => b[1].ok + b[1].fail + b[1].cancel - (a[1].ok + a[1].fail + a[1].cancel)
      );
      for (const [name, g] of sorted.slice(0, 6)) {
        const d = g.ok + g.fail;
        const pct = d > 0 ? `${Math.round((g.ok / d) * 100)}%` : "n/a";
        let durPart = "";
        if (g.durations.length > 0) {
          const avg = g.durations.reduce((acc, v) => acc + v, 0) / g.durations.length;
          const minD = Math.min(...g.durations);
          const maxD = Math.max(...g.durations);
          durPart = ` | avg ${fmtDurationSec(avg)} (${fmtDurationSec(minD)}-${fmtDurationSec(maxD)})`;
        }
        lines.push(`- <b>${escapeHtml(name)}</b>: ${g.ok}/${d} (${pct})${escapeHtml(durPart)}`);
      }
    }

    if (relsByRom.size > 0) {
      lines.push("");
      lines.push("<b>Release Trends (Image / Ccache)</b>");
      const orderedRoms = [
        ...RELEASE_ROM_ORDER.filter((r) => relsByRom.has(r)),
        ...[...relsByRom.keys()].filter((r) => !RELEASE_ROM_ORDER.includes(r)),
      ];
      for (const rom of orderedRoms.slice(0, 5)) {
        const list = relsByRom.get(rom);
        const latestEntry = list[0].audit.entries[0] || {};
        const prevEntry = list[1] && list[1].audit.entries[0] ? list[1].audit.entries[0] : null;
        const bits = [];
        const curImg = Number(latestEntry.image_size_bytes || 0);
        const prevImg = prevEntry ? Number(prevEntry.image_size_bytes || 0) : 0;
        if (curImg > 0) {
          if (prevImg > 0) {
            bits.push(`Image ${fmtMiB(curImg)} (${fmtSignedMiB(curImg - prevImg)})`);
          } else {
            bits.push(`Image ${fmtMiB(curImg)}`);
          }
        }
        const curHit = latestEntry.ccache_hit_rate_pct;
        const prevHit = prevEntry ? prevEntry.ccache_hit_rate_pct : undefined;
        if (typeof curHit === "number" && Number.isFinite(curHit)) {
          let ccTag = "";
          if (typeof prevHit === "number" && Number.isFinite(prevHit) && prevHit >= 70 && curHit < 50) {
            ccTag = " [COLD]";
          } else if (curHit < 40) {
            ccTag = " [LOW]";
          }
          bits.push(`ccache ${curHit.toFixed(1)}%${ccTag}`);
        }
        const dur = latestEntry.duration_seconds;
        if (typeof dur === "number" && Number.isFinite(dur) && dur > 0) {
          bits.push(fmtDurationSec(dur));
        }
        if (bits.length > 0) {
          lines.push(`- <b>${escapeHtml(rom)}</b>: ${escapeHtml(bits.join(" | "))}`);
        }
      }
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

  return {
    text,
    parse_mode: "HTML",
    reply_markup: {
      inline_keyboard: [
        STATS_QUICK_FILTERS.map((f) => ({
          text: f.key === cleanFilter ? `[${f.label}]` : f.label,
          callback_data: `stats:f:${f.key}`,
        })),
        [
          { text: "Refresh", callback_data: `stats:f:${cleanFilter}` },
          { text: "Health", callback_data: "health:refresh" },
          { text: "Menu", callback_data: "menu:root" },
        ],
      ],
    },
  };
}

export async function renderStatsMessage(env, filterQuery = "", opts = {}) {
  const repo = repoFromEnv(env);
  const [runsRes, relsRes] = await Promise.all([
    ghFetch(env, `/repos/${repo}/actions/runs?per_page=50`),
    fetchGitHubPublicFallback(env, `/repos/${repo}/releases?per_page=30`),
  ]);
  if (!runsRes.ok && !relsRes.ok) {
    return {
      text: `Failed to fetch build stats (runs HTTP ${runsRes.status}, releases HTTP ${relsRes.status}).`,
      reply_markup: {
        inline_keyboard: [[{ text: "Retry", callback_data: "stats:f:" }, { text: "Menu", callback_data: "menu:root" }]],
      },
    };
  }
  const runsPayload = runsRes.ok ? await runsRes.json().catch(() => ({})) : {};
  const relsPayload = relsRes.ok ? await relsRes.json().catch(() => []) : [];
  const runs = Array.isArray(runsPayload.workflow_runs) ? runsPayload.workflow_runs : [];
  const rels = Array.isArray(relsPayload) ? relsPayload : [];
  return summarizeBuildStats(runs, rels, repo, filterQuery, opts);
}

export function findStaleDuplicateRuns(runs) {
  const active = (Array.isArray(runs) ? runs : []).filter(
    (r) => r && ACTIVE_RUN_STATUSES.has(String(r.status || "").toLowerCase())
  );
  const groups = new Map();
  for (const run of active) {
    const wfKey = String(run.workflow_id || run.name || "workflow");
    const branchKey = String(run.head_branch || "default");
    const groupKey = `${wfKey}::${branchKey}`;
    if (!groups.has(groupKey)) groups.set(groupKey, []);
    groups.get(groupKey).push(run);
  }
  const stale = [];
  for (const list of groups.values()) {
    if (list.length <= 1) continue;
    list.sort((a, b) => {
      const ta = Date.parse(a.created_at || "") || 0;
      const tb = Date.parse(b.created_at || "") || 0;
      if (tb !== ta) return tb - ta;
      return Number(b.run_number || b.id || 0) - Number(a.run_number || a.id || 0);
    });
    for (const oldRun of list.slice(1)) {
      stale.push(oldRun);
    }
  }
  return stale;
}

export function summarizeQueueRuns(runs, repo, nowMs = Date.now()) {
  const active = (Array.isArray(runs) ? runs : [])
    .filter((r) => r && ACTIVE_RUN_STATUSES.has(String(r.status || "").toLowerCase()))
    .sort((a, b) => (Date.parse(b.created_at || "") || 0) - (Date.parse(a.created_at || "") || 0));
  const stale = findStaleDuplicateRuns(active);
  const staleIds = new Set(stale.map((r) => String(r.id)));

  const lines = [`<b>Active Build Queue</b> — <code>${escapeHtml(repo)}</code>`];
  const keyboard = [];

  if (active.length === 0) {
    lines.push("");
    lines.push("No queued or running workflows right now.");
  } else {
    lines.push(`Active: <b>${active.length}</b>${stale.length > 0 ? ` (${stale.length} stale duplicate${stale.length > 1 ? "s" : ""})` : ""}`);
    lines.push("");
    for (const run of active.slice(0, 8)) {
      const st = String(run.status || "").toUpperCase();
      const startedMs = Date.parse(run.run_started_at || run.created_at || "");
      const elapsedSec = Number.isFinite(startedMs) && startedMs > 0 ? Math.max(0, Math.round((nowMs - startedMs) / 1000)) : 0;
      const elapsedStr = elapsedSec > 0 ? fmtDurationSec(elapsedSec) : "just now";
      const dupMark = staleIds.has(String(run.id)) ? " [STALE DUP]" : "";
      const wfName = String(run.name || "Workflow");
      const branch = String(run.head_branch || "main");
      const runNum = run.run_number ? `#${run.run_number}` : `#${run.id}`;
      const runUrl = run.html_url || `https://github.com/${repo}/actions/runs/${run.id}`;
      lines.push(
        `- [${escapeHtml(st)}] <a href="${escapeHtml(runUrl)}">${escapeHtml(wfName)} ${escapeHtml(runNum)}</a> (${escapeHtml(branch)}, ${escapeHtml(elapsedStr)})${dupMark}`
      );
      if (keyboard.length < 5 && run.id) {
        keyboard.push([
          { text: `Cancel ${runNum} (${wfName.slice(0, 18)})`, callback_data: `queue:cancel:${run.id}` },
        ]);
      }
    }
    if (active.length > 8) {
      lines.push(`... (+${active.length - 8} more active runs)`);
    }
    if (stale.length > 0) {
      keyboard.push([
        { text: `Cancel Stale Duplicates (${stale.length})`, callback_data: "queue:dedup" },
      ]);
    }
  }

  keyboard.push([
    { text: "Refresh Queue", callback_data: "queue:refresh" },
    { text: "Status", callback_data: "status:refresh" },
    { text: "Menu", callback_data: "menu:root" },
  ]);

  return {
    text: lines.join("\n"),
    parse_mode: "HTML",
    reply_markup: { inline_keyboard: keyboard },
  };
}

export async function renderQueueMessage(env) {
  const repo = repoFromEnv(env);
  const res = await ghFetch(env, `/repos/${repo}/actions/runs?per_page=30`);
  if (!res.ok) {
    return {
      text: `Failed to fetch workflow queue (HTTP ${res.status}).`,
      reply_markup: {
        inline_keyboard: [[{ text: "Retry", callback_data: "queue:refresh" }, { text: "Menu", callback_data: "menu:root" }]],
      },
    };
  }
  const payload = await res.json().catch(() => ({}));
  const runs = Array.isArray(payload.workflow_runs) ? payload.workflow_runs : [];
  return summarizeQueueRuns(runs, repo);
}

export function isValidRollbackTag(tag) {
  const clean = String(tag || "").trim();
  if (!clean || isProtectedInternalTag(clean)) return false;
  return /^[A-Za-z0-9._-]{1,48}$/.test(clean);
}

export function summarizeRollbackCandidates(releases, repo, filterQuery = "", opts = {}) {
  const sourceMap = (opts && opts.sourceKeyToRom) || DEFAULT_SOURCE_KEY_TO_ROM;
  const classifyRom = (opts && opts.classifyReleaseRom) || ((r) => classifyReleaseRom(r, sourceMap));
  const cleanFilter = String(filterQuery || "").trim().toLowerCase().replace(/\s+/g, "-").replace(/[^a-z0-9._-]/g, "").slice(0, 24);
  const filterRom = cleanFilter ? (sourceMap[cleanFilter] || "") : "";
  const flashableZipsOf = (rel) =>
    (Array.isArray(rel && rel.assets) ? rel.assets : []).filter(
      (a) => a && /\.zip$/i.test(String(a.name || "")) && !/^restore-boot-/i.test(String(a.name || ""))
    );
  const valid = (Array.isArray(releases) ? releases : []).filter((rel) => {
    if (!rel || rel.draft) return false;
    const tag = String(rel.tag_name || "").trim();
    if (!isValidRollbackTag(tag)) return false;
    if (flashableZipsOf(rel).length === 0) return false;
    if (!cleanFilter) return true;
    const rom = classifyRom(rel);
    if (filterRom && rom.toLowerCase() === filterRom.toLowerCase()) return true;
    const hay = `${tag} ${rel.name || ""} ${rom}`.toLowerCase();
    return hay.includes(cleanFilter);
  });

  const picked = valid.slice(0, 5);
  const lines = [
    `<b>Fast Rollback</b> — <code>${escapeHtml(repo)}</code>${cleanFilter ? ` (filter: <code>${escapeHtml(cleanFilter)}</code>)` : ""}`,
  ];
  const keyboard = [];

  if (picked.length === 0) {
    lines.push("");
    lines.push("No published rollback candidates found for this filter.");
  } else {
    lines.push("Select a verified release to re-post to Public or trigger a pinned rebuild:");
    lines.push("");
    for (const rel of picked) {
      const tag = String(rel.tag_name || "").trim();
      const date = String(rel.published_at || rel.created_at || "").slice(0, 10) || "n/a";
      const rom = classifyRom(rel);
      const body = String(rel.body || "");
      const auditMatch = body.match(/<!--\s*release-audit:\s*([\s\S]*?)\s*-->/);
      let kmiTag = "";
      if (auditMatch) {
        try {
          const parsed = JSON.parse(auditMatch[1]);
          const first = parsed && Array.isArray(parsed.entries) ? parsed.entries[0] : null;
          if (first && first.kmi && first.kmi.status) {
            kmiTag = ` | KMI ${String(first.kmi.status).toUpperCase()}`;
          }
        } catch {
          // ignore malformed audit marker
        }
      }
      const zips = flashableZipsOf(rel);
      const url = rel.html_url || `https://github.com/${repo}/releases/tag/${encodeURIComponent(tag)}`;
      lines.push(
        `- <a href="${escapeHtml(url)}">${escapeHtml(tag)}</a> (${escapeHtml(rom)}, ${escapeHtml(date)}, ${zips.length} ZIP${zips.length === 1 ? "" : "s"}${escapeHtml(kmiTag)})`
      );
      keyboard.push([{ text: `Rollback: ${tag}`, callback_data: `rb:ask:${tag}` }]);
    }
  }

  keyboard.push([
    { text: "All", callback_data: "rb:list:" },
    { text: "AOSPA", callback_data: "rb:list:aospa" },
    { text: "EvoX", callback_data: "rb:list:evolutionx" },
    { text: "Melt", callback_data: "rb:list:melt" },
  ]);
  keyboard.push([
    { text: "Queue", callback_data: "queue:refresh" },
    { text: "Menu", callback_data: "menu:root" },
  ]);

  return {
    text: lines.join("\n"),
    parse_mode: "HTML",
    reply_markup: { inline_keyboard: keyboard },
  };
}

export function renderRollbackConfirm(tag, repo) {
  if (!isValidRollbackTag(tag)) return null;
  const relUrl = `https://github.com/${repo}/releases/tag/${encodeURIComponent(tag)}`;
  return {
    text: [
      `<b>Confirm Rollback: <code>${escapeHtml(tag)}</code></b>`,
      `Release: <a href="${escapeHtml(relUrl)}">${escapeHtml(tag)}</a>`,
      "",
      "- <b>Re-Post to Public</b>: re-publishes this verified release ZIP &amp; checksum to Telegram channel (promote-release.yml, force=true).",
      "- <b>Pinned Rebuild</b>: re-builds exact pinned commits from this release (reproduce.yml).",
    ].join("\n"),
    parse_mode: "HTML",
    reply_markup: {
      inline_keyboard: [
        [
          { text: "Re-Post to Public", callback_data: `rb:repost:${tag}` },
          { text: "Pinned Rebuild", callback_data: `rb:rebuild:${tag}` },
        ],
        [
          { text: "Back to Rollback", callback_data: "rb:list:" },
          { text: "Menu", callback_data: "menu:root" },
        ],
      ],
    },
  };
}

export async function renderRollbackMessage(env, filterQuery = "", opts = {}) {
  const repo = repoFromEnv(env);
  const res = await fetchGitHubPublicFallback(env, `/repos/${repo}/releases?per_page=50`);
  if (!res.ok) {
    return {
      text: `Failed to fetch releases for rollback (HTTP ${res.status}).`,
      reply_markup: {
        inline_keyboard: [[{ text: "Retry", callback_data: "rb:list:" }, { text: "Menu", callback_data: "menu:root" }]],
      },
    };
  }
  const releases = await res.json().catch(() => []);
  return summarizeRollbackCandidates(releases, repo, filterQuery, opts);
}

export async function renderStatusMessage(env, opts = {}) {
  const buildSet =
    opts && opts.buildWorkflowNames instanceof Set
      ? opts.buildWorkflowNames
      : DEFAULT_BUILD_WORKFLOW_NAMES;
  const repo = repoFromEnv(env);
  const res = await ghFetch(env, `/repos/${repo}/actions/runs?per_page=25`);
  if (!res.ok) {
    return {
      text: `Failed to fetch workflow status (HTTP ${res.status}).`,
      reply_markup: {
        inline_keyboard: [[{ text: "Retry", callback_data: "status:refresh" }]],
      },
    };
  }
  const data = await res.json();
  const allRuns = Array.isArray(data.workflow_runs) ? data.workflow_runs : [];
  if (allRuns.length === 0) {
    return {
      text: "No workflow runs found.",
      reply_markup: {
        inline_keyboard: [[{ text: "Menu", callback_data: "menu:root" }]],
      },
    };
  }
  const isActive = (r) => r.status === "in_progress" || r.status === "queued" || r.status === "waiting" || r.status === "pending";
  const buildRuns = allRuns.filter((r) => isActive(r) || buildSet.has(r.name));
  const runs = (buildRuns.length > 0 ? buildRuns : allRuns).slice(0, 6);
  const stamp = new Date().toISOString().slice(11, 19);
  const lines = [`Build Status (${repo})`, ""];
  const cancelRow = [];
  const logsRow = [];
  for (const r of runs) {
    const state = r.status === "completed" ? r.conclusion || "done" : r.status;
    lines.push(`${statusIcon(r)} ${r.name} #${r.run_number} — ${state}`);
    if (isActive(r) && cancelRow.length < 3) {
      cancelRow.push({ text: `Cancel #${r.run_number}`, callback_data: `cancel:${r.id}` });
    }
    if ((r.conclusion === "failure" || r.conclusion === "timed_out") && logsRow.length < 2) {
      logsRow.push({ text: `Logs #${r.run_number}`, callback_data: `logs:${r.id}` });
    }
  }
  lines.push("", `Updated ${stamp} UTC`);
  const keyboard = [];
  if (cancelRow.length > 0) keyboard.push(cancelRow);
  if (logsRow.length > 0) keyboard.push(logsRow);
  keyboard.push([
    { text: "Refresh", callback_data: "status:refresh" },
    { text: "Open Actions", url: `https://github.com/${repo}/actions` },
    { text: "Menu", callback_data: "menu:root" },
  ]);
  return { text: lines.join("\n"), reply_markup: { inline_keyboard: keyboard } };
}

export function createOpsHealth({
  buildWorkflowNames,
  healthWorkflowNames,
  statsWorkflowNames,
  sourceKeyToRom,
  classifyReleaseRom: customClassifyRom,
} = {}) {
  const buildSet =
    buildWorkflowNames instanceof Set
      ? buildWorkflowNames
      : Array.isArray(buildWorkflowNames)
        ? new Set(buildWorkflowNames)
        : DEFAULT_BUILD_WORKFLOW_NAMES;
  const healthList = Array.isArray(healthWorkflowNames)
    ? Object.freeze([...healthWorkflowNames])
    : DEFAULT_HEALTH_WORKFLOW_NAMES;
  const statsSet =
    statsWorkflowNames instanceof Set
      ? statsWorkflowNames
      : Array.isArray(statsWorkflowNames)
        ? new Set(statsWorkflowNames)
        : DEFAULT_STATS_WORKFLOW_NAMES;
  const sourceMap = Object.freeze({
    ...DEFAULT_SOURCE_KEY_TO_ROM,
    ...(sourceKeyToRom && typeof sourceKeyToRom === "object" ? sourceKeyToRom : {}),
  });
  const classifyRom =
    typeof customClassifyRom === "function" ? customClassifyRom : (rel) => classifyReleaseRom(rel, sourceMap);
  const opts = {
    buildWorkflowNames: buildSet,
    healthWorkflowNames: healthList,
    statsWorkflowNames: statsSet,
    sourceKeyToRom: sourceMap,
    classifyReleaseRom: classifyRom,
  };
  return {
    OPS_ACTIONS,
    getOpsAction,
    renderOpsMenu,
    renderOpsConfirm,
    parseTokenExpiryHeader,
    summarizeHealth: (runs, rateLimit, repo, tokenExpiry = null, extraOpts = {}) =>
      summarizeHealth(runs, rateLimit, repo, tokenExpiry, { ...opts, ...(extraOpts && typeof extraOpts === "object" ? extraOpts : {}) }),
    renderHealthMessage: (env) => renderHealthMessage(env, opts),
    summarizeRunLogs,
    renderLogsMessage,
    renderCheckCommandMessage,
    summarizeBuildStats: (runs, releases, repo, filterQuery = "") =>
      summarizeBuildStats(runs, releases, repo, filterQuery, opts),
    renderStatsMessage: (env, filterQuery = "") => renderStatsMessage(env, filterQuery, opts),
    findStaleDuplicateRuns,
    summarizeQueueRuns,
    renderQueueMessage,
    isValidRollbackTag,
    summarizeRollbackCandidates: (releases, repo, filterQuery = "") =>
      summarizeRollbackCandidates(releases, repo, filterQuery, opts),
    renderRollbackConfirm,
    renderRollbackMessage: (env, filterQuery = "") => renderRollbackMessage(env, filterQuery, opts),
    renderStatusMessage: (env) => renderStatusMessage(env, opts),
  };
}
