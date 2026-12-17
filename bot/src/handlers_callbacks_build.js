/**
 * Telegram inline callback handler for build menu state machine, presets, releases/diff/stats, drafts, and changelog.
 */

import {
  dispatchWorkflow,
  escapeHtml,
  fetchGitHubPublicFallback,
  ghFetch,
  isProtectedInternalTag,
  repoFromEnv,
  tgApi,
} from "./core.js";

export function createBuildCallbackHandler(deps) {
  const {
    LKM_BRANCHES,
    LKM_VARIANTS,
    PREFLIGHT_ALLOWED_SOURCES,
    opsHealth,
    releasesDiff,
    changelog,
    getBuildPreset,
    renderPresetsMenu,
    renderPresetConfirm,
    decodeState,
    applyStateAction,
    buildWorkflowPayload,
    renderRootMenu,
    renderMenu,
    parseRebuildCommand,
  } = deps;

  const { renderStatsMessage } = opsHealth;
  const {
    applyReleaseVerification,
    findReleaseByTagOrId,
    parseVerifiedStamp,
    renderDiffMessage,
    renderDraftsMessage,
    renderReleaseRebuildConfirm,
    renderReleasesMessage,
  } = releasesDiff;
  const { renderChangelogMessage, renderChangelogPicker } = changelog;

  return async function handleBuildCallback(cb, env, ctx) {
    const { data, msg, editBase } = ctx;

    if (data === "menu:root") {
      const root = renderRootMenu();
      await tgApi(env, "editMessageText", { ...editBase, text: root.text, reply_markup: root.reply_markup });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
      return true;
    }

    if (data.startsWith("compat:lkm:")) {
      const parts = data.split(":");
      const branch = String(parts[2] || "").trim().toLowerCase();
      const sha = String(parts[3] || "").trim();
      if (!LKM_BRANCHES.includes(branch) || (sha && !/^[0-9a-fA-F]{7,40}$/.test(sha))) {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: "Invalid LKM branch or commit SHA.",
          show_alert: true,
        });
        return true;
      }
      const dispatched = await dispatchWorkflow(env, {
        workflow: "build-aospa-lkm.yml",
        label: `AOSPA LKM (${branch}${sha ? ` @ ${sha}` : ""})`,
        inputs: {
          source_branch: branch,
          ksu_variant: "KernelSU-Official",
          include_nomount: "true",
          ...(sha ? { kernel_ref: sha } : {}),
        },
      });
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: dispatched.ok
          ? `AOSPA LKM build started for ${branch} @ ${sha}\nWorkflow: build-aospa-lkm.yml`
          : `Failed to dispatch build-aospa-lkm.yml: ${dispatched.error}`,
        reply_markup: {
          inline_keyboard: [
            ...(dispatched.ok ? [[{ text: "Open Actions", url: dispatched.actionsUrl }]] : []),
            [{ text: "Menu", callback_data: "menu:root" }],
          ],
        },
      });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
      return true;
    }

    if (data.startsWith("fix:") || data.startsWith("lkm:go:")) {
      const stripAndNotify = async (prefix, text, actionsUrl, toastText) => {
        const remainingRows = Array.isArray(msg.reply_markup?.inline_keyboard)
          ? msg.reply_markup.inline_keyboard.filter(
              (row) => Array.isArray(row) && !row.some((btn) => String(btn?.callback_data || "").startsWith(prefix)),
            )
          : [];
        await tgApi(env, "editMessageReplyMarkup", {
          chat_id: msg.chat.id,
          message_id: msg.message_id,
          reply_markup: { inline_keyboard: remainingRows },
        });
        await tgApi(env, "sendMessage", {
          chat_id: msg.chat.id,
          ...(msg.message_thread_id ? { message_thread_id: msg.message_thread_id } : {}),
          text,
          disable_web_page_preview: true,
          reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: actionsUrl }]] },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: toastText });
      };

      if (data.startsWith("fix:")) {
        const parts = data.split(":");
        const code = String(parts[1] || "").trim();
        const runId = String(parts[2] || "").trim();
        const fixSpecs = {
          thin: { label: "Retry with ThinLTO", overrides: { override_lto: "thin" } },
          sus_s: { label: "Retry with SUSFS=stable", overrides: { override_susfs: "stable" } },
          sus_0: { label: "Retry without SUSFS", overrides: { override_susfs: "none" } },
          nm_0: { label: "Retry without NoMount", overrides: { override_nomount: "none" } },
          same: { label: "Retry Failed Jobs", overrides: {} },
        };
        const spec = Object.prototype.hasOwnProperty.call(fixSpecs, code) ? fixSpecs[code] : null;
        if (!spec || !/^\d+$/.test(runId)) {
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid recovery action or run ID.", show_alert: true });
          return true;
        }
        const repo = repoFromEnv(env);
        let ok = false;
        let errMsg = "";
        let mode = "reproduce.yml";
        let actionsUrl = `https://github.com/${repo}/actions/runs/${encodeURIComponent(runId)}`;
        if (code === "same") {
          try {
            const rerunRes = await ghFetch(
              env,
              `/repos/${repo}/actions/runs/${encodeURIComponent(runId)}/rerun-failed-jobs`,
              { method: "POST" },
            );
            if (rerunRes.ok || rerunRes.status === 201) {
              ok = true;
              mode = "rerun-failed-jobs";
            }
          } catch {
            // Fall back to reproduce.yml below.
          }
        }
        if (!ok) {
          const dispatched = await dispatchWorkflow(env, {
            workflow: "reproduce.yml",
            label: `${spec.label} (#${runId})`,
            inputs: { run_id: runId, ...spec.overrides },
          });
          ok = dispatched.ok;
          errMsg = dispatched.error || "";
          if (dispatched.actionsUrl) actionsUrl = dispatched.actionsUrl;
        }
        if (ok) {
          await stripAndNotify("fix:", `Recovery started: ${spec.label} (run #${runId})\nMode: ${mode}`, actionsUrl, `${spec.label}...`);
        } else {
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: `Recovery failed: ${String(errMsg || "unknown").slice(0, 140)}`, show_alert: true });
        }
        return true;
      }

      const parts = data.split(":");
      const branch = String(parts[2] || "").trim().toLowerCase();
      const triple = String(parts[3] || "").trim().toLowerCase();
      const validTriple = triple === "latest" || /^[0-9a-f]{7,12}-m[0-9a-f]{6,12}-d[0-9a-f]{6,12}$/.test(triple);
      if (!LKM_BRANCHES.includes(branch) || !validTriple) {
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid AOSPA LKM branch or triple.", show_alert: true });
        return true;
      }
      const dispatched = await dispatchWorkflow(env, {
        workflow: "build-aospa-lkm.yml",
        label: `AOSPA LKM (${branch} @ ${triple})`,
        inputs: {
          source_branch: branch,
          ksu_variant: "All",
          include_nomount: "true",
          kernel_ref: triple === "latest" ? "" : triple,
          draft_release: "true",
        },
      });
      if (dispatched.ok) {
        await stripAndNotify("lkm:go:", `AOSPA LKM All build started (${branch} @ ${triple})\nWorkflow: build-aospa-lkm.yml`, dispatched.actionsUrl, `Dispatched LKM (${branch})...`);
      } else {
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: `Failed to dispatch LKM: ${String(dispatched.error || "unknown").slice(0, 140)}`, show_alert: true });
      }
      return true;
    }

    if (data === "presets:list") {
      const view = renderPresetsMenu();
      await tgApi(env, "editMessageText", { ...editBase, text: view.text, reply_markup: view.reply_markup });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
      return true;
    }

    if (data.startsWith("preset:ask:")) {
      const pid = data.slice("preset:ask:".length);
      const view = renderPresetConfirm(pid);
      if (!view) {
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Unknown preset" });
        return true;
      }
      await tgApi(env, "editMessageText", { ...editBase, text: view.text, reply_markup: view.reply_markup });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
      return true;
    }

    if (data.startsWith("preset:go:")) {
      const pid = data.slice("preset:go:".length);
      const preset = getBuildPreset(pid);
      if (!preset) {
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Unknown preset" });
        return true;
      }
      const dispatched = await dispatchWorkflow(env, {
        workflow: preset.workflow,
        label: preset.label,
        inputs: preset.inputs,
      });
      if (dispatched.ok) {
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: [
            `Build started: ${preset.label}`,
            `Workflow: ${preset.workflow}`,
            `Profile: ${preset.summary}`,
          ].join("\n"),
          reply_markup: {
            inline_keyboard: [
              [
                { text: "Open Actions", url: dispatched.actionsUrl },
                { text: "Status", callback_data: "status:refresh" },
              ],
            ],
          },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Workflow dispatched" });
      } else {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: `Failed: ${dispatched.error}`.slice(0, 190),
          show_alert: true,
        });
      }
      return true;
    }

    if (data.startsWith("rel:f:")) {
      const filterQ = data.slice("rel:f:".length);
      const view = await renderReleasesMessage(env, filterQ);
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: view.text,
        ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
        reply_markup: view.reply_markup,
      });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Updated" });
      return true;
    }

    if (data.startsWith("diff:f:")) {
      const filterQ = data.slice("diff:f:".length);
      const view = await renderDiffMessage(env, filterQ);
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: view.text,
        ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
        ...(view.reply_markup ? { reply_markup: view.reply_markup } : {}),
      });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Updated" });
      return true;
    }

    if (data.startsWith("stats:f:")) {
      const filterQ = data.slice("stats:f:".length);
      const view = await renderStatsMessage(env, filterQ);
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: view.text,
        ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
        reply_markup: view.reply_markup,
      });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Updated" });
      return true;
    }

    if (data.startsWith("rel:ask:")) {
      const relId = data.slice("rel:ask:".length);
      if (!/^\d+$/.test(relId)) {
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid release ID" });
        return true;
      }
      const view = await renderReleaseRebuildConfirm(env, relId);
      if (view.error) {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: view.error.slice(0, 190),
          show_alert: true,
        });
        return true;
      }
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: view.text,
        reply_markup: view.reply_markup,
      });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
      return true;
    }

    if (data.startsWith("rel:go:")) {
      const relId = data.slice("rel:go:".length);
      if (!/^\d+$/.test(relId)) {
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid release ID" });
        return true;
      }
      const repo = repoFromEnv(env);
      const relRes = await fetchGitHubPublicFallback(env, `/repos/${repo}/releases/${encodeURIComponent(relId)}`);
      if (!relRes.ok) {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: `Failed to load release #${relId} (HTTP ${relRes.status})`.slice(0, 190),
          show_alert: true,
        });
        return true;
      }
      const rel = await relRes.json();
      const parsed = parseRebuildCommand(String(rel.tag_name || "").trim());
      if (!parsed || parsed.error) {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: (parsed && parsed.error ? parsed.error : "Invalid release tag").slice(0, 190),
          show_alert: true,
        });
        return true;
      }
      const dispatched = await dispatchWorkflow(env, parsed);
      if (dispatched.ok) {
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: [
            `Rebuild started: ${parsed.inputs.release_tag}`,
            `Workflow: reproduce.yml`,
          ].join("\n"),
          reply_markup: {
            inline_keyboard: [
              [
                { text: "Open Actions", url: dispatched.actionsUrl },
                { text: "Status", callback_data: "status:refresh" },
              ],
            ],
          },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Rebuild dispatched" });
      } else {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: `Failed: ${dispatched.error}`.slice(0, 190),
          show_alert: true,
        });
      }
      return true;
    }

    if (data.startsWith("draft:")) {
      const repo = repoFromEnv(env);
      if (data === "draft:list") {
        const view = await renderDraftsMessage(env);
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          reply_markup: view.reply_markup,
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
        return true;
      }

      const parts = data.split(":");
      const act = String(parts[1] || "").trim();
      const relId = String(parts[2] || "").trim();
      if (!/^\d+$/.test(relId) || !["pask", "pgo", "dask", "dgo", "vgo"].includes(act)) {
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid draft action or release ID.", show_alert: true });
        return true;
      }

      if (act === "vgo") {
        const res = await applyReleaseVerification(env, { relId, clear: false, device: "", note: "" });
        if (!res.ok) {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: String(res.error || "Verification failed").slice(0, 190),
            show_alert: true,
          });
          return true;
        }
        const view = await renderDraftsMessage(env);
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          reply_markup: view.reply_markup,
        });
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: `Marked ${res.rel.tag_name || relId} as Tested on device.`,
        });
        return true;
      }

      const found = await findReleaseByTagOrId(env, { relId });
      if (!found.ok) {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: String(found.error || "Release not found").slice(0, 190),
          show_alert: true,
        });
        return true;
      }
      const rel = found.rel;
      const tag = String(rel.tag_name || "").trim();
      if (!tag || !/^[A-Za-z0-9._-]+$/.test(tag) || isProtectedInternalTag(tag)) {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: "Invalid or protected release tag.",
          show_alert: true,
        });
        return true;
      }

      if (act === "pask") {
        const verified = parseVerifiedStamp(rel.body);
        const warnLine = verified
          ? `Device Verified (${escapeHtml(verified.date || "yes")}): <code>${escapeHtml(verified.device || "marble")}</code>`
          : "Warning: Not marked Verified on device yet (use /verify &lt;tag&gt; or tap Verify first if desired).";
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: [
            `<b>Confirm Promote Release</b>`,
            `Tag: <code>${escapeHtml(tag)}</code>`,
            warnLine,
            "",
            "This publishes the release to stable and uploads its ZIP to the public Telegram channel.",
          ].join("\n"),
          parse_mode: "HTML",
          reply_markup: {
            inline_keyboard: [
              [
                { text: "Confirm Promote", callback_data: `draft:pgo:${rel.id}` },
                { text: "Back", callback_data: "draft:list" },
              ],
            ],
          },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
        return true;
      }

      if (act === "pgo") {
        const dispatched = await dispatchWorkflow(env, {
          workflow: "promote-release.yml",
          label: `Promote Release ${tag}`,
          inputs: { tag, send_public: "true", dry_run: "false", force: "false" },
        });
        if (!dispatched.ok) {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Failed: ${String(dispatched.error || "unknown").slice(0, 140)}`,
            show_alert: true,
          });
          return true;
        }
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: `Promotion started: <code>${escapeHtml(tag)}</code>\nWorkflow: promote-release.yml`,
          parse_mode: "HTML",
          reply_markup: {
            inline_keyboard: [
              [
                { text: "Open Actions", url: dispatched.actionsUrl },
                { text: "Back to Drafts", callback_data: "draft:list" },
              ],
            ],
          },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: `Promoting ${tag}...` });
        return true;
      }

      if (rel.draft !== true) {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: `Refused: '${tag}' is not a draft release (already published).`,
          show_alert: true,
        });
        return true;
      }

      if (act === "dask") {
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: [
            `<b>Confirm Delete Draft</b>`,
            `Tag: <code>${escapeHtml(tag)}</code>`,
            `Title: ${escapeHtml(rel.name || tag)}`,
            "",
            "This permanently removes the untested draft release from GitHub.",
          ].join("\n"),
          parse_mode: "HTML",
          reply_markup: {
            inline_keyboard: [
              [
                { text: "Confirm Delete Draft", callback_data: `draft:dgo:${rel.id}` },
                { text: "Cancel", callback_data: "draft:list" },
              ],
            ],
          },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
        return true;
      }

      if (act === "dgo") {
        const delRes = await ghFetch(env, `/repos/${repo}/releases/${encodeURIComponent(rel.id)}`, {
          method: "DELETE",
        });
        if (!delRes.ok && delRes.status !== 204) {
          const hint =
            delRes.status === 403 || delRes.status === 401
              ? " Ensure GH_TOKEN has Contents: Read & write."
              : "";
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Delete failed (HTTP ${delRes.status}).${hint}`.slice(0, 190),
            show_alert: true,
          });
          return true;
        }
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: `Deleted draft ${tag}` });
        const view = await renderDraftsMessage(env);
        const refreshedText = view.parse_mode === "HTML" ? view.text : escapeHtml(view.text);
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: `Deleted draft <code>${escapeHtml(tag)}</code>.\n\n${refreshedText}`,
          parse_mode: "HTML",
          reply_markup: view.reply_markup,
        });
        return true;
      }
      return false;
    }

    if (data.startsWith("cl:")) {
      if (data === "cl:menu") {
        const view = renderChangelogPicker();
        await tgApi(env, "editMessageText", { ...editBase, text: view.text, reply_markup: view.reply_markup });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
        return true;
      }
      if (data.startsWith("cl:v:")) {
        const targetKey = data.slice("cl:v:".length).trim();
        const view = await renderChangelogMessage(env, targetKey);
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          ...(view.reply_markup ? { reply_markup: view.reply_markup } : {}),
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
        return true;
      }
      if (data.startsWith("cl:pf:")) {
        const srcKey = data.slice("cl:pf:".length).trim().toLowerCase();
        if (!PREFLIGHT_ALLOWED_SOURCES.has(srcKey)) {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Pre-flight is not supported for '${srcKey}'.`,
            show_alert: true,
          });
          return true;
        }
        const dispatched = await dispatchWorkflow(env, {
          workflow: "preflight.yml",
          label: `Pre-Flight Guard (${srcKey})`,
          inputs: {
            device: "marble",
            kernel_source: srcKey,
            source_ref: "",
            susfs: "latest",
            extra_kconfig: "",
            notify_telegram: "true",
          },
        });
        if (!dispatched.ok) {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Failed: ${String(dispatched.error || "unknown").slice(0, 140)}`,
            show_alert: true,
          });
          return true;
        }
        await tgApi(env, "sendMessage", {
          chat_id: msg.chat.id,
          ...(msg.message_thread_id ? { message_thread_id: msg.message_thread_id } : {}),
          text: `Pre-Flight Guard started (${srcKey}).\nWorkflow: preflight.yml`,
          disable_web_page_preview: true,
          reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: `Pre-Flight started (${srcKey})` });
        return true;
      }
      await tgApi(env, "answerCallbackQuery", {
        callback_query_id: cb.id,
        text: "Unknown changelog action.",
        show_alert: false,
      });
      return true;
    }

    const decoded = decodeState(data);
    if (!decoded) {
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Menu expired, run /build again." });
      return true;
    }

    if (decoded.action === "go") {
      const payload = buildWorkflowPayload(decoded.state);
      const dispatched = await dispatchWorkflow(env, payload);
      if (dispatched.ok) {
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: [
            `Build started: ${payload.label}`,
            `Workflow: ${payload.workflow}`,
          ].join("\n"),
          reply_markup: {
            inline_keyboard: [
              [
                { text: "Open Actions", url: dispatched.actionsUrl },
                { text: "Status", callback_data: "status:refresh" },
              ],
            ],
          },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Workflow dispatched" });
      } else {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: `Failed: ${dispatched.error}`.slice(0, 190),
          show_alert: true,
        });
      }
      return true;
    }

    const updated = decoded.action ? applyStateAction(decoded.state, decoded.action) : decoded.state;
    if (decoded.state.kind === "l" && decoded.action === "nm" && LKM_VARIANTS[decoded.state.vr] === "NoMount-only") {
      await tgApi(env, "answerCallbackQuery", {
        callback_query_id: cb.id,
        text: "NoMount-only requires NoMount enabled.",
        show_alert: false,
      });
      return true;
    }
    if (decoded.action && decoded.action.startsWith("m") && updated.m === decoded.state.m) {
      await tgApi(env, "answerCallbackQuery", {
        callback_query_id: cb.id,
        text: "At least 1 manager must stay enabled.",
        show_alert: false,
      });
      return true;
    }
    const view = renderMenu(updated);
    await tgApi(env, "editMessageText", { ...editBase, text: view.text, reply_markup: view.reply_markup });
    await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
    return true;
  };
}
