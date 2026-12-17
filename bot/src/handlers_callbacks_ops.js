/**
 * Telegram inline callback handler for channel/news, operations, health, logs, queue, and rollback actions.
 */

import {
  cancelWorkflowRun,
  dispatchWorkflow,
  escapeHtml,
  ghFetch,
  isProtectedInternalTag,
  repoFromEnv,
  tgApi,
} from "./core.js";
import {
  VALID_NEWS_FEED_RE,
  extractAnnounceFromPreviewMessage,
  extractYankFromPreviewMessage,
  renderChannelMessage,
  renderNewsMessage,
  sanitizeAnnounceBody,
} from "./channel_news.js";

export function createOpsCallbackHandler(deps) {
  const { opsHealth, releasesDiff } = deps;
  const {
    findStaleDuplicateRuns,
    getOpsAction,
    isValidRollbackTag,
    renderHealthMessage,
    renderLogsMessage,
    renderOpsConfirm,
    renderOpsMenu,
    renderQueueMessage,
    renderRollbackConfirm,
    renderRollbackMessage,
    renderStatusMessage,
  } = opsHealth;
  const { renderLatestMessage } = releasesDiff;

  return async function handleOpsCallback(cb, env, ctx) {
    const { data, msg, editBase } = ctx;

    if (data.startsWith("chan:")) {
      if (data === "chan:view") {
        const view = await renderChannelMessage(env);
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          reply_markup: view.reply_markup,
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
        return true;
      }

      if (data.startsWith("chan:tag:")) {
        const tag = data.slice("chan:tag:".length).trim();
        if (!tag || !/^[A-Za-z0-9._-]+$/.test(tag) || isProtectedInternalTag(tag)) {
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid tag.", show_alert: true });
          return true;
        }
        const view = await renderChannelMessage(env, tag);
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          reply_markup: view.reply_markup,
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
        return true;
      }

      if (data === "chan:act:refresh-index" || data === "chan:act:repin-index") {
        const action = data.endsWith("repin-index") ? "repin-index" : "refresh-index";
        const dispatched = await dispatchWorkflow(env, {
          workflow: "channel-manager.yml",
          label: action === "repin-index" ? "Re-Pin Channel Index" : "Refresh Channel Index",
          inputs: { action, tag: "", note: "", clear_note: "false", slot: "", dry_run: "false" },
        });
        if (dispatched.ok) {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Dispatched ${action}...`,
          });
          await tgApi(env, "sendMessage", {
            chat_id: msg.chat.id,
            ...(msg.message_thread_id ? { message_thread_id: msg.message_thread_id } : {}),
            text: `Channel index job started (${action}).\nWorkflow: channel-manager.yml`,
            disable_web_page_preview: true,
            reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] },
          });
        } else {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Failed: ${String(dispatched.error || "unknown").slice(0, 140)}`,
            show_alert: true,
          });
        }
        return true;
      }

      if (data.startsWith("chan:sync:") || data.startsWith("chan:clr:")) {
        const clearNote = data.startsWith("chan:clr:");
        const tag = data.slice(clearNote ? "chan:clr:".length : "chan:sync:".length).trim();
        if (!tag || !/^[A-Za-z0-9._-]+$/.test(tag) || isProtectedInternalTag(tag)) {
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid tag.", show_alert: true });
          return true;
        }
        const action = clearNote ? "edit-caption" : "sync-caption";
        const dispatched = await dispatchWorkflow(env, {
          workflow: "channel-manager.yml",
          label: `${clearNote ? "Clear Caption Note" : "Sync Caption"} (${tag})`,
          inputs: {
            action,
            tag,
            note: "",
            clear_note: clearNote ? "true" : "false",
            slot: "",
            dry_run: "false",
          },
        });
        if (dispatched.ok) {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Dispatched ${action} for ${tag}...`,
          });
          await tgApi(env, "sendMessage", {
            chat_id: msg.chat.id,
            ...(msg.message_thread_id ? { message_thread_id: msg.message_thread_id } : {}),
            text: `Channel caption job started for ${tag} (${action}).\nWorkflow: channel-manager.yml`,
            disable_web_page_preview: true,
            reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] },
          });
        } else {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Failed: ${String(dispatched.error || "unknown").slice(0, 140)}`,
            show_alert: true,
          });
        }
        return true;
      }

      if (data.startsWith("chan:rmask:")) {
        const tag = data.slice("chan:rmask:".length).trim();
        if (!tag || !/^[A-Za-z0-9._-]+$/.test(tag) || isProtectedInternalTag(tag)) {
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid tag.", show_alert: true });
          return true;
        }
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: `<b>Confirm Remove Slot</b>\n\nRemove <code>${escapeHtml(tag)}</code> from the live pinned Latest Releases Index?\n(This does not delete the ZIP message in the channel.)`,
          parse_mode: "HTML",
          reply_markup: {
            inline_keyboard: [
              [
                { text: "Confirm Remove", callback_data: `chan:rmgo:${tag}` },
                { text: "Cancel", callback_data: `chan:tag:${tag}` },
              ],
            ],
          },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
        return true;
      }

      if (data.startsWith("chan:rmgo:")) {
        const tag = data.slice("chan:rmgo:".length).trim();
        if (!tag || !/^[A-Za-z0-9._-]+$/.test(tag) || isProtectedInternalTag(tag)) {
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid tag.", show_alert: true });
          return true;
        }
        const dispatched = await dispatchWorkflow(env, {
          workflow: "channel-manager.yml",
          label: `Remove Channel Index Slot (${tag})`,
          inputs: {
            action: "remove-slot",
            tag: "",
            note: "",
            clear_note: "false",
            slot: tag,
            dry_run: "false",
          },
        });
        if (dispatched.ok) {
          await tgApi(env, "editMessageText", {
            ...editBase,
            text: `Remove slot job started for <code>${escapeHtml(tag)}</code>.\nWorkflow: channel-manager.yml`,
            parse_mode: "HTML",
            reply_markup: {
              inline_keyboard: [
                [{ text: "Open Actions", url: dispatched.actionsUrl }],
                [{ text: "Back to Channel", callback_data: "chan:view" }],
              ],
            },
          });
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: `Removing ${tag} from index...` });
        } else {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Failed: ${String(dispatched.error || "unknown").slice(0, 140)}`,
            show_alert: true,
          });
        }
        return true;
      }
      return false;
    }

    if (data.startsWith("news:")) {
      if (data === "news:view") {
        const view = await renderNewsMessage(env);
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          reply_markup: view.reply_markup,
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
        return true;
      }

      if (data.startsWith("news:feed:")) {
        const fid = data.slice("news:feed:".length).trim().toLowerCase();
        if (!fid || !VALID_NEWS_FEED_RE.test(fid)) {
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid feed id.", show_alert: true });
          return true;
        }
        const view = await renderNewsMessage(env, fid);
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          reply_markup: view.reply_markup,
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
        return true;
      }

      if (data === "news:dir" || data === "news:repin") {
        const action = data === "news:repin" ? "repin-directory" : "refresh-directory";
        const dispatched = await dispatchWorkflow(env, {
          workflow: "news-feed.yml",
          label: action === "repin-directory" ? "Re-Pin APK & Tools Directory" : "Refresh APK & Tools Directory",
          inputs: { action, feed_id: "", dry_run: "false", force_post: "false", seed_only: "false" },
        });
        if (dispatched.ok) {
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: `Dispatched ${action}...` });
          await tgApi(env, "sendMessage", {
            chat_id: msg.chat.id,
            ...(msg.message_thread_id ? { message_thread_id: msg.message_thread_id } : {}),
            text: `News directory job started (${action}).\nWorkflow: news-feed.yml`,
            disable_web_page_preview: true,
            reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] },
          });
        } else {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Failed: ${String(dispatched.error || "unknown").slice(0, 140)}`,
            show_alert: true,
          });
        }
        return true;
      }

      const parts = data.split(":");
      const op = parts[1] || "";
      const fid = (parts[2] || "").trim().toLowerCase();
      if ((op === "run" || op === "dry" || op === "seed" || op === "force" || op === "mute" || op === "unmute") && (!fid || VALID_NEWS_FEED_RE.test(fid))) {
        if ((op === "force" || op === "mute" || op === "unmute") && !fid) {
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Missing feed id.", show_alert: true });
          return true;
        }
        const wfAction = (op === "mute" || op === "unmute") ? op : "poll";
        const dispatched = await dispatchWorkflow(env, {
          workflow: "news-feed.yml",
          label: `News ${op}${fid ? ` (${fid})` : ""}`,
          inputs: {
            action: wfAction,
            feed_id: fid,
            dry_run: op === "dry" ? "true" : "false",
            force_post: op === "force" ? "true" : "false",
            seed_only: op === "seed" ? "true" : "false",
          },
        });
        if (dispatched.ok) {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Dispatched news ${op}${fid ? ` (${fid})` : ""}...`,
          });
          await tgApi(env, "sendMessage", {
            chat_id: msg.chat.id,
            ...(msg.message_thread_id ? { message_thread_id: msg.message_thread_id } : {}),
            text: `News feed job started (${op}${fid ? `: ${fid}` : ""}).\nWorkflow: news-feed.yml`,
            disable_web_page_preview: true,
            reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] },
          });
        } else {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Failed: ${String(dispatched.error || "unknown").slice(0, 140)}`,
            show_alert: true,
          });
        }
        return true;
      }
      return false;
    }

    if (data.startsWith("ann:")) {
      if (data === "ann:cancel") {
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: "Announcement cancelled.",
          reply_markup: { inline_keyboard: [] },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Cancelled" });
        return true;
      }
      const mAnn = data.match(/^ann:go:(channel|news):(0|1)$/);
      if (mAnn) {
        const target = mAnn[1];
        const silent = mAnn[2] === "1";
        const bodyText = extractAnnounceFromPreviewMessage(msg);
        if (!bodyText) {
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Could not read announcement body.", show_alert: true });
          return true;
        }
        const rechecked = sanitizeAnnounceBody(bodyText);
        if (!rechecked || rechecked.error) {
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: rechecked ? rechecked.error : "Invalid announcement", show_alert: true });
          return true;
        }
        const dispatched = await dispatchWorkflow(env, {
          workflow: "news-feed.yml",
          label: `Announcement (${target}${silent ? ", silent" : ""})`,
          inputs: {
            action: "announce",
            feed_id: "",
            dry_run: "false",
            force_post: "false",
            seed_only: "false",
            announce_target: target,
            announce_text: rechecked.text,
            announce_silent: silent ? "true" : "false",
          },
        });
        if (dispatched.ok) {
          await tgApi(env, "editMessageText", {
            ...editBase,
            text: `<b>Announcement dispatched</b>\nTarget: <code>${escapeHtml(target)}</code> (${silent ? "silent" : "normal"})\n\n<pre>${escapeHtml(rechecked.text)}</pre>`,
            parse_mode: "HTML",
            reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] },
          });
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Announcement dispatched!" });
        } else {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Failed: ${String(dispatched.error || "unknown").slice(0, 140)}`,
            show_alert: true,
          });
        }
        return true;
      }
      return false;
    }

    if (data.startsWith("yank:")) {
      if (data === "yank:cancel") {
        await tgApi(env, "editMessageText", { ...editBase, text: "Release yank cancelled." });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Cancelled" });
        return true;
      }
      if (data.startsWith("yank:go:")) {
        const parts = data.split(":");
        const announceFlag = parts[2] === "1" ? "true" : "false";
        const dryFlag = parts[3] === "1" ? "true" : "false";
        const extracted = extractYankFromPreviewMessage(msg);
        if (!extracted.tag || !/^[A-Za-z0-9._-]+$/.test(extracted.tag) || isProtectedInternalTag(extracted.tag)) {
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Could not read release tag.", show_alert: true });
          return true;
        }
        const dispatched = await dispatchWorkflow(env, {
          workflow: "channel-manager.yml",
          label: `Yank ${extracted.tag}`,
          inputs: {
            action: "yank-release",
            tag: extracted.tag,
            note: extracted.reason,
            clear_note: "false",
            slot: "",
            announce_yank: announceFlag,
            dry_run: dryFlag,
          },
        });
        if (dispatched.ok) {
          await tgApi(env, "editMessageText", {
            ...editBase,
            text: `Release yank started for ${extracted.tag} (${dryFlag === "true" ? "dry-run" : "live"}).\nWorkflow: channel-manager.yml`,
            reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] },
          });
          await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: `Yanking ${extracted.tag}...` });
        } else {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Failed: ${String(dispatched.error || "unknown").slice(0, 140)}`,
            show_alert: true,
          });
        }
        return true;
      }
      return false;
    }

    if (data.startsWith("promote:") || data.startsWith("klpromote:")) {
      const isApp = data.startsWith("klpromote:");
      const prefix = isApp ? "klpromote" : "promote";
      const firstColon = data.indexOf(":");
      const secondColon = data.indexOf(":", firstColon + 1);
      const action = secondColon > firstColon ? data.slice(firstColon + 1, secondColon) : "";
      const tag = secondColon > firstColon ? data.slice(secondColon + 1).trim() : "";
      const validTag = isApp
        ? /^(?:latest|v?[0-9][0-9A-Za-z._-]{0,48})$/.test(tag)
        : /^[A-Za-z0-9._-]+$/.test(tag);
      if (!tag || !validTag || isProtectedInternalTag(tag)) {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: isApp ? "Invalid KerneLab release tag." : "Invalid or protected release tag.",
          show_alert: true,
        });
        return true;
      }
      const existingRows = Array.isArray(msg.reply_markup?.inline_keyboard)
        ? msg.reply_markup.inline_keyboard.filter(
            (row) => Array.isArray(row) && !row.some((btn) => String(btn?.callback_data || "").startsWith(`${prefix}:`)),
          )
        : [];
      const markupBase = { chat_id: msg.chat.id, message_id: msg.message_id };

      if (action === "ask") {
        await tgApi(env, "editMessageReplyMarkup", {
          ...markupBase,
          reply_markup: {
            inline_keyboard: [
              [
                { text: "Confirm Promote", callback_data: `${prefix}:go:${tag}` },
                { text: "Cancel", callback_data: `${prefix}:no:${tag}` },
              ],
              ...existingRows,
            ],
          },
        });
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: `Tap Confirm Promote to publish ${isApp ? `KerneLab ${tag}` : tag} to public channel.`,
        });
        return true;
      }

      if (action === "no") {
        await tgApi(env, "editMessageReplyMarkup", {
          ...markupBase,
          reply_markup: {
            inline_keyboard: [
              [{ text: "Promote to Public", callback_data: `${prefix}:ask:${tag}` }],
              ...existingRows,
            ],
          },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Cancelled." });
        return true;
      }

      if (action === "go" || action === "run") {
        const workflow = isApp ? "promote-kernelab.yml" : "promote-release.yml";
        const label = isApp ? `Promote KerneLab ${tag}` : `Promote Release ${tag}`;
        const inputs = isApp
          ? { tag, note: "", dry_run: "false" }
          : { tag, send_public: "true", dry_run: "false", force: "false" };
        const dispatched = await dispatchWorkflow(env, { workflow, label, inputs });
        if (dispatched.ok) {
          await tgApi(env, "editMessageReplyMarkup", {
            ...markupBase,
            reply_markup: { inline_keyboard: existingRows },
          });
          await tgApi(env, "sendMessage", {
            chat_id: msg.chat.id,
            ...(msg.message_thread_id ? { message_thread_id: msg.message_thread_id } : {}),
            text: `${isApp ? `KerneLab promotion started: ${tag}` : `Promotion started: ${label}`}\nWorkflow: ${workflow}`,
            disable_web_page_preview: true,
            reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] },
          });
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: isApp ? `Promoting KerneLab ${tag}...` : `Promoting ${tag}...`,
          });
        } else {
          await tgApi(env, "answerCallbackQuery", {
            callback_query_id: cb.id,
            text: `Failed to dispatch promote: ${String(dispatched.error || "unknown").slice(0, 140)}`,
            show_alert: true,
          });
        }
        return true;
      }
      return false;
    }

    if (data === "ops:list") {
      const view = renderOpsMenu();
      await tgApi(env, "editMessageText", { ...editBase, text: view.text, reply_markup: view.reply_markup });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
      return true;
    }

    if (data.startsWith("ops:ask:")) {
      const opId = data.slice("ops:ask:".length);
      const view = renderOpsConfirm(opId);
      if (!view) {
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Unknown operation" });
        return true;
      }
      await tgApi(env, "editMessageText", { ...editBase, text: view.text, reply_markup: view.reply_markup });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
      return true;
    }

    if (data.startsWith("ops:go:")) {
      const opId = data.slice("ops:go:".length);
      const op = getOpsAction(opId);
      if (!op) {
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Unknown operation" });
        return true;
      }
      const dispatched = await dispatchWorkflow(env, {
        workflow: op.workflow,
        label: op.label,
        inputs: op.inputs,
      });
      if (dispatched.ok) {
        await tgApi(env, "editMessageText", {
          ...editBase,
          text: [
            `Operation started: ${op.label}`,
            `Workflow: ${op.workflow}`,
            `Action: ${op.summary}`,
          ].join("\n"),
          reply_markup: {
            inline_keyboard: [
              [
                { text: "Open Actions", url: dispatched.actionsUrl },
                { text: "Health", callback_data: "health:refresh" },
              ],
            ],
          },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Operation dispatched" });
      } else {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: `Failed: ${dispatched.error}`.slice(0, 190),
          show_alert: true,
        });
      }
      return true;
    }

    if (data === "health:refresh") {
      const view = await renderHealthMessage(env);
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: view.text,
        ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
        reply_markup: view.reply_markup,
      });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Updated" });
      return true;
    }

    if (data.startsWith("logs:")) {
      const runId = data.slice("logs:".length);
      if (!/^\d+$/.test(runId)) {
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid run ID" });
        return true;
      }
      const view = await renderLogsMessage(env, runId);
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: view.text,
        ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
        ...(view.reply_markup ? { reply_markup: view.reply_markup } : {}),
      });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Loaded logs" });
      return true;
    }

    if (data === "status:refresh") {
      const view = await renderStatusMessage(env);
      await tgApi(env, "editMessageText", { ...editBase, text: view.text, reply_markup: view.reply_markup });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Updated" });
      return true;
    }

    if (data === "latest:refresh" || data.startsWith("latest:r:")) {
      const filterQ = data.startsWith("latest:r:") ? data.slice("latest:r:".length) : "";
      const view = await renderLatestMessage(env, filterQ);
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: view.text,
        ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
        reply_markup: view.reply_markup,
      });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Updated" });
      return true;
    }

    if (data === "queue:refresh") {
      const view = await renderQueueMessage(env);
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: view.text,
        ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
        reply_markup: view.reply_markup,
      });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Queue updated" });
      return true;
    }

    if (data.startsWith("queue:cancel:")) {
      const runId = data.slice("queue:cancel:".length);
      if (!/^\d+$/.test(runId)) {
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid run ID", show_alert: true });
        return true;
      }
      const res = await cancelWorkflowRun(env, runId);
      const view = await renderQueueMessage(env);
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: view.text,
        ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
        reply_markup: view.reply_markup,
      });
      await tgApi(env, "answerCallbackQuery", {
        callback_query_id: cb.id,
        text: res.ok ? `Cancel requested for #${runId}` : `Failed: ${res.error}`,
        show_alert: !res.ok,
      });
      return true;
    }

    if (data === "queue:dedup") {
      const repo = repoFromEnv(env);
      const runsRes = await ghFetch(env, `/repos/${repo}/actions/runs?per_page=30`);
      if (!runsRes.ok) {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: `Failed to fetch runs (HTTP ${runsRes.status})`,
          show_alert: true,
        });
        return true;
      }
      const payload = await runsRes.json().catch(() => ({}));
      const runs = Array.isArray(payload.workflow_runs) ? payload.workflow_runs : [];
      const stale = findStaleDuplicateRuns(runs);
      let cancelled = 0;
      for (const r of stale) {
        const res = await cancelWorkflowRun(env, r.id);
        if (res.ok) cancelled += 1;
      }
      const view = await renderQueueMessage(env);
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: view.text,
        ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
        reply_markup: view.reply_markup,
      });
      await tgApi(env, "answerCallbackQuery", {
        callback_query_id: cb.id,
        text: stale.length === 0 ? "No stale duplicates found" : `Cancelled ${cancelled}/${stale.length} stale duplicate(s)`,
      });
      return true;
    }

    if (data.startsWith("rb:list:")) {
      const filterQ = data.slice("rb:list:".length);
      const view = await renderRollbackMessage(env, filterQ);
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: view.text,
        ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
        reply_markup: view.reply_markup,
      });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Updated" });
      return true;
    }

    if (data.startsWith("rb:ask:")) {
      const tag = data.slice("rb:ask:".length);
      const view = renderRollbackConfirm(tag, repoFromEnv(env));
      if (!view) {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: "Invalid or protected release tag.",
          show_alert: true,
        });
        return true;
      }
      await tgApi(env, "editMessageText", {
        ...editBase,
        text: view.text,
        parse_mode: view.parse_mode,
        reply_markup: view.reply_markup,
      });
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
      return true;
    }

    if (data.startsWith("rb:repost:") || data.startsWith("rb:rebuild:")) {
      const isRepost = data.startsWith("rb:repost:");
      const tag = data.slice(isRepost ? "rb:repost:".length : "rb:rebuild:".length);
      if (!isValidRollbackTag(tag)) {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: "Invalid or protected release tag.",
          show_alert: true,
        });
        return true;
      }
      const dispatchSpec = isRepost
        ? {
            workflow: "promote-release.yml",
            label: `Rollback Re-Post (${tag})`,
            inputs: { tag, send_public: "true", dry_run: "false", force: "true" },
          }
        : {
            workflow: "reproduce.yml",
            label: `Rollback Pinned Rebuild (${tag})`,
            inputs: { release_tag: tag, dry_run: "false" },
          };
      const dispatched = await dispatchWorkflow(env, dispatchSpec);
      if (dispatched.ok) {
        await tgApi(env, "sendMessage", {
          chat_id: msg.chat.id,
          ...(msg.message_thread_id ? { message_thread_id: msg.message_thread_id } : {}),
          text: `Rollback started: ${dispatchSpec.label}\nWorkflow: ${dispatchSpec.workflow}`,
          disable_web_page_preview: true,
          reply_markup: {
            inline_keyboard: [
              [
                { text: "Open Actions", url: dispatched.actionsUrl },
                { text: "Queue", callback_data: "queue:refresh" },
              ],
            ],
          },
        });
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: `Dispatched ${dispatchSpec.workflow}` });
      } else {
        await tgApi(env, "answerCallbackQuery", {
          callback_query_id: cb.id,
          text: `Failed: ${String(dispatched.error || "unknown").slice(0, 140)}`,
          show_alert: true,
        });
      }
      return true;
    }

    if (data.startsWith("cancel:")) {
      const runId = data.slice("cancel:".length);
      if (!/^\d+$/.test(runId)) {
        await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Invalid run ID" });
        return true;
      }
      const res = await cancelWorkflowRun(env, runId);
      await tgApi(env, "answerCallbackQuery", {
        callback_query_id: cb.id,
        text: res.ok ? "Cancel requested" : `Failed: ${res.error}`,
        show_alert: !res.ok,
      });
      const view = await renderStatusMessage(env);
      await tgApi(env, "editMessageText", { ...editBase, text: view.text, reply_markup: view.reply_markup });
      return true;
    }

    return false;
  };
}
