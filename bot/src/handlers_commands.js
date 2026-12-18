/**
 * Telegram slash-command message router extracted from bot/src/handlers.js.
 */

import {
  cancelWorkflowRun,
  dispatchWorkflow,
  escapeHtml,
  isAllowedUser,
  repoFromEnv,
  sanitizeError,
  tgApi,
  utf8ByteLen,
} from "./core.js";
import {
  parseAnnounceCommand,
  parseEditCaptionCommand,
  parseNewsCommand,
  parsePinIndexCommand,
  parsePromoteAppCommand,
  parsePromoteCommand,
  parseYankCommand,
  renderAnnounceConfirm,
  renderChannelMessage,
  renderNewsMessage,
  renderYankConfirm,
} from "./channel_news.js";
import { LICENSE_COMMANDS } from "./license.js";

export function createMessageHandler(deps) {
  const {
    opsHealth,
    releasesDiff,
    changelog,
    licenseManager,
    renderPresetsMenu,
    renderPresetConfirm,
    renderRootMenu,
    parseQuickCommand,
    parseLkmCommand,
    parseRebuildCommand,
    parseDryRunCommand,
    parsePreflightCommand,
    parseTestSusfsCommand,
    parseMatrixCommand,
    helpText,
  } = deps;

  const {
    OPS_ACTIONS,
    renderOpsConfirm,
    renderOpsMenu,
    renderHealthMessage,
    renderStatsMessage,
    renderCheckCommandMessage,
    renderLogsMessage,
    renderStatusMessage,
    renderQueueMessage,
    renderRollbackMessage,
  } = opsHealth;

  const {
    parseVerifyCommand,
    applyReleaseVerification,
    renderDraftsMessage,
    renderCompatMessage,
    renderLatestMessage,
    renderReleasesMessage,
    renderDiffMessage,
  } = releasesDiff;

  const { renderChangelogMessage } = changelog;

  return async function handleMessage(msg, env) {
    const fromId = msg.from && msg.from.id;
    if (!isAllowedUser(fromId, env)) return;

    const text = String(msg.text || "").trim();
    if (!text.startsWith("/")) return;

    const chatId = msg.chat.id;
    const threadId = msg.message_thread_id;
    const replyBase = {
      chat_id: chatId,
      disable_web_page_preview: true,
      ...(threadId ? { message_thread_id: threadId } : {}),
    };

    const match = text.match(/^\/([a-zA-Z0-9_]+)(?:@[a-zA-Z0-9_]+)?(?:\s+([\s\S]*))?$/);
    if (!match) return;
    const cmd = match[1].toLowerCase();
    const rest = (match[2] || "").trim();

    try {
      if (cmd === "start" || cmd === "help") {
        const root = renderRootMenu();
        await tgApi(env, "sendMessage", { ...replyBase, text: helpText(), reply_markup: root.reply_markup });
        return;
      }

      if (cmd === "build" || cmd === "menu") {
        const root = renderRootMenu();
        await tgApi(env, "sendMessage", { ...replyBase, text: root.text, reply_markup: root.reply_markup });
        return;
      }

      if (LICENSE_COMMANDS.has(cmd)) {
        const view = await licenseManager.handleLicenseCommand(cmd, rest, env);
        if (view) {
          await tgApi(env, "sendMessage", {
            ...replyBase,
            text: view.text,
            ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
            ...(view.reply_markup ? { reply_markup: view.reply_markup } : {}),
          });
        }
        return;
      }

      if (cmd === "presets" || cmd === "preset") {
        if (rest) {
          const confirmView = renderPresetConfirm(rest);
          if (!confirmView) {
            const ids = deps.BUILD_PRESETS.map((p) => p.id).join(", ");
            await tgApi(env, "sendMessage", { ...replyBase, text: `Unknown preset '${rest}'. Available: ${ids}` });
            return;
          }
          await tgApi(env, "sendMessage", { ...replyBase, text: confirmView.text, reply_markup: confirmView.reply_markup });
          return;
        }
        const view = renderPresetsMenu();
        await tgApi(env, "sendMessage", { ...replyBase, text: view.text, reply_markup: view.reply_markup });
        return;
      }

      if (cmd === "ops") {
        if (rest) {
          const confirmView = renderOpsConfirm(rest);
          if (!confirmView) {
            const ids = OPS_ACTIONS.map((op) => op.id).join(", ");
            await tgApi(env, "sendMessage", { ...replyBase, text: `Unknown operation '${rest}'. Available: ${ids}` });
            return;
          }
          await tgApi(env, "sendMessage", { ...replyBase, text: confirmView.text, reply_markup: confirmView.reply_markup });
          return;
        }
        const view = renderOpsMenu();
        await tgApi(env, "sendMessage", { ...replyBase, text: view.text, reply_markup: view.reply_markup });
        return;
      }

      if (cmd === "health") {
        const view = await renderHealthMessage(env);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          reply_markup: view.reply_markup,
        });
        return;
      }

      if (cmd === "stats") {
        const view = await renderStatsMessage(env, rest);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          reply_markup: view.reply_markup,
        });
        return;
      }

      if (cmd === "check") {
        const view = renderCheckCommandMessage();
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          parse_mode: view.parse_mode,
          reply_markup: view.reply_markup,
        });
        return;
      }

      if (cmd === "verify" || cmd === "verified") {
        const parsed = parseVerifyCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const res = await applyReleaseVerification(env, parsed);
        if (!res.ok) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Verification failed: ${res.error}` });
          return;
        }
        const rel = res.rel;
        const relTag = String(rel.tag_name || parsed.tag).trim();
        const lines = res.clear
          ? [`<b>Cleared Device Verification</b> — <code>${escapeHtml(relTag)}</code>`]
          : [
              `<b>Device Verification Saved</b> — <code>${escapeHtml(relTag)}</code>`,
              `Device: <code>${escapeHtml(res.stamp.device)}</code> | Date: <code>${escapeHtml(res.stamp.date)}</code>`,
              ...(res.stamp.note ? [`Summary: ${escapeHtml(res.stamp.note)}`] : []),
              ...(res.kmiError ? ["Warning: dmesg_kmi=ERROR detected in pasted report. Review before promoting."] : []),
            ];
        const kb = [];
        const row1 = [];
        if (rel.draft || rel.prerelease) {
          const promCb = `promote:ask:${relTag}`;
          if (utf8ByteLen(promCb) <= 64) {
            row1.push({ text: "Promote to Public", callback_data: promCb });
          }
          row1.push({ text: "Drafts", callback_data: "draft:list" });
        } else {
          const syncCb = `chan:sync:${relTag}`;
          if (utf8ByteLen(syncCb) <= 64) {
            row1.push({ text: "Sync Channel Caption", callback_data: syncCb });
          }
        }
        if (row1.length > 0) kb.push(row1);
        if (rel.html_url) {
          kb.push([{ text: "Open Release", url: rel.html_url }]);
        }
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: lines.join("\n"),
          parse_mode: "HTML",
          ...(kb.length ? { reply_markup: { inline_keyboard: kb } } : {}),
        });
        return;
      }

      if (cmd === "drafts" || cmd === "draft") {
        const view = await renderDraftsMessage(env);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          ...(view.reply_markup ? { reply_markup: view.reply_markup } : {}),
        });
        return;
      }

      if (cmd === "changelog" || cmd === "cl") {
        const view = await renderChangelogMessage(env, rest);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          ...(view.reply_markup ? { reply_markup: view.reply_markup } : {}),
        });
        return;
      }

      if (cmd === "compat") {
        const view = await renderCompatMessage(env, rest);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          ...(view.reply_markup ? { reply_markup: view.reply_markup } : {}),
        });
        return;
      }

      if (cmd === "promoteapp" || cmd === "kernelab") {
        const parsed = parsePromoteAppCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const dispatched = await dispatchWorkflow(env, parsed);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: dispatched.ok
            ? `KerneLab promotion started: ${parsed.label}\nWorkflow: promote-kernelab.yml`
            : `Failed to dispatch promote-kernelab.yml: ${dispatched.error}`,
          ...(dispatched.ok ? { reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] } } : {}),
        });
        return;
      }

      if (cmd === "promote") {
        const parsed = parsePromoteCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const dispatched = await dispatchWorkflow(env, parsed);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: dispatched.ok
            ? `Promotion started: ${parsed.label}\nWorkflow: promote-release.yml`
            : `Failed to dispatch promote-release.yml: ${dispatched.error}`,
          ...(dispatched.ok ? { reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] } } : {}),
        });
        return;
      }

      if (cmd === "channel" || cmd === "chan") {
        const view = await renderChannelMessage(env, rest.trim());
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          ...(view.reply_markup ? { reply_markup: view.reply_markup } : {}),
        });
        return;
      }

      if (cmd === "editcaption" || cmd === "caption") {
        const parsed = parseEditCaptionCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const dispatched = await dispatchWorkflow(env, parsed);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: dispatched.ok
            ? `Channel update started: ${parsed.label}\nWorkflow: channel-manager.yml`
            : `Failed to dispatch channel-manager.yml: ${dispatched.error}`,
          ...(dispatched.ok ? { reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] } } : {}),
        });
        return;
      }

      if (cmd === "pinindex" || cmd === "index") {
        const parsed = parsePinIndexCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const dispatched = await dispatchWorkflow(env, parsed);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: dispatched.ok
            ? `Channel index job started: ${parsed.label}\nWorkflow: channel-manager.yml`
            : `Failed to dispatch channel-manager.yml: ${dispatched.error}`,
          ...(dispatched.ok ? { reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] } } : {}),
        });
        return;
      }

      if (cmd === "news") {
        const parsed = parseNewsCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        if (parsed.mode === "view") {
          const view = await renderNewsMessage(env, parsed.feedId);
          await tgApi(env, "sendMessage", {
            ...replyBase,
            text: view.text,
            ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
            ...(view.reply_markup ? { reply_markup: view.reply_markup } : {}),
          });
          return;
        }
        const dispatched = await dispatchWorkflow(env, parsed);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: dispatched.ok
            ? `News feed job started: ${parsed.label}\nWorkflow: news-feed.yml`
            : `Failed to dispatch news-feed.yml: ${dispatched.error}`,
          ...(dispatched.ok ? { reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] } } : {}),
        });
        return;
      }

      if (cmd === "announce") {
        const parsed = parseAnnounceCommand(rest, repoFromEnv(env));
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const confirmView = renderAnnounceConfirm(parsed);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: confirmView.text,
          parse_mode: confirmView.parse_mode,
          reply_markup: confirmView.reply_markup,
        });
        return;
      }

      if (cmd === "yank") {
        const parsed = parseYankCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const confirmView = renderYankConfirm(parsed);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: confirmView.text,
          parse_mode: confirmView.parse_mode,
          reply_markup: confirmView.reply_markup,
        });
        return;
      }

      if (cmd === "logs" || cmd === "log") {
        const view = await renderLogsMessage(env, rest);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          ...(view.reply_markup ? { reply_markup: view.reply_markup } : {}),
        });
        return;
      }

      if (cmd === "status") {
        const view = await renderStatusMessage(env);
        await tgApi(env, "sendMessage", { ...replyBase, text: view.text, reply_markup: view.reply_markup });
        return;
      }

      if (cmd === "latest") {
        const view = await renderLatestMessage(env, rest);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          reply_markup: view.reply_markup,
        });
        return;
      }

      if (cmd === "releases" || cmd === "rel") {
        const view = await renderReleasesMessage(env, rest);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          reply_markup: view.reply_markup,
        });
        return;
      }

      if (cmd === "diff") {
        const view = await renderDiffMessage(env, rest);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          ...(view.reply_markup ? { reply_markup: view.reply_markup } : {}),
        });
        return;
      }

      if (cmd === "id" || cmd === "whoami") {
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: `Telegram User ID: <code>${escapeHtml(fromId)}</code>\nChat ID: <code>${escapeHtml(chatId)}</code>\n\nSet this User ID in GitHub Secret/Variable <code>TELEGRAM_ADMIN_CHAT_ID</code> for private build notifications.`,
          parse_mode: "HTML",
        });
        return;
      }

      if (cmd === "rebuild" || cmd === "reproduce") {
        const parsed = parseRebuildCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const dispatched = await dispatchWorkflow(env, parsed);
        if (dispatched.ok) {
          await tgApi(env, "sendMessage", {
            ...replyBase,
            text: `Workflow started: ${parsed.label}\nWorkflow: reproduce.yml`,
            reply_markup: {
              inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]],
            },
          });
        } else {
          await tgApi(env, "sendMessage", {
            ...replyBase,
            text: `Failed to dispatch reproduce.yml: ${dispatched.error}`,
          });
        }
        return;
      }

      if (cmd === "dryrun" || cmd === "dry_run") {
        const parsed = parseDryRunCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const dispatched = await dispatchWorkflow(env, parsed);
        if (dispatched.ok) {
          const tgNote = parsed.inputs.send_telegram === "true"
            ? "\nMatrix summary will be sent to Telegram upon completion (~2-3 min)."
            : "\nTelegram notification disabled (check GitHub Actions).";
          await tgApi(env, "sendMessage", {
            ...replyBase,
            text: `Dry-run started: ${parsed.label}${tgNote}`,
            reply_markup: {
              inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]],
            },
          });
        } else {
          await tgApi(env, "sendMessage", {
            ...replyBase,
            text: `Failed to dispatch dry-run.yml: ${dispatched.error}`,
          });
        }
        return;
      }

      if (cmd === "preflight" || cmd === "pre_flight") {
        const parsed = parsePreflightCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid /preflight command."}` });
          return;
        }
        const dispatched = await dispatchWorkflow(env, parsed);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: dispatched.ok
            ? `Pre-flight guard started: ${parsed.label}\n${parsed.inputs.notify_telegram === "true" ? "Report will be sent to Admin chat (~20s)." : "Telegram report disabled (check GitHub Actions)."}`
            : `Failed to dispatch preflight.yml: ${dispatched.error}`,
          ...(dispatched.ok ? { reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] } } : {}),
        });
        return;
      }

      if (cmd === "testsusfs" || cmd === "test_susfs") {
        const parsed = parseTestSusfsCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const dispatched = await dispatchWorkflow(env, parsed);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: dispatched.ok
            ? `Sandbox started: ${parsed.label}\nResult will be sent to Admin DM (~60s).`
            : `Failed to dispatch test-susfs.yml: ${dispatched.error}`,
          ...(dispatched.ok ? { reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] } } : {}),
        });
        return;
      }

      if (cmd === "matrix") {
        const parsed = parseMatrixCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const dispatched = await dispatchWorkflow(env, parsed);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: dispatched.ok
            ? `Matrix started: ${parsed.label}\nSummary will be sent to Admin DM (~2 min).`
            : `Failed to dispatch compat-matrix.yml: ${dispatched.error}`,
          ...(dispatched.ok ? { reply_markup: { inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]] } } : {}),
        });
        return;
      }

      if (cmd === "queue" || cmd === "q") {
        const view = await renderQueueMessage(env);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          reply_markup: view.reply_markup,
        });
        return;
      }

      if (cmd === "rollback" || cmd === "rb") {
        const view = await renderRollbackMessage(env, rest);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: view.text,
          ...(view.parse_mode ? { parse_mode: view.parse_mode } : {}),
          reply_markup: view.reply_markup,
        });
        return;
      }

      if (cmd === "cancel") {
        if (!/^\d+$/.test(rest)) {
          await tgApi(env, "sendMessage", { ...replyBase, text: "Format: /cancel <run_id> (or use /status and tap Cancel)." });
          return;
        }
        const res = await cancelWorkflowRun(env, rest);
        await tgApi(env, "sendMessage", {
          ...replyBase,
          text: res.ok ? `Cancel requested for run #${rest}.` : `Failed to cancel run #${rest} (${res.error}).`,
        });
        return;
      }

      if (cmd === "lkm") {
        const parsed = parseLkmCommand(rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const dispatched = await dispatchWorkflow(env, parsed);
        if (dispatched.ok) {
          await tgApi(env, "sendMessage", {
            ...replyBase,
            text: `Workflow started: ${parsed.label}\nWorkflow: ${parsed.workflow}`,
            reply_markup: {
              inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]],
            },
          });
        } else {
          await tgApi(env, "sendMessage", {
            ...replyBase,
            text: `Failed to dispatch ${parsed.workflow}: ${dispatched.error}`,
          });
        }
        return;
      }

      if (cmd === "aospa" || cmd === "aosp" || cmd === "melt" || cmd === "bouquet") {
        const parsed = parseQuickCommand(cmd, rest);
        if (!parsed || parsed.error) {
          await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${parsed ? parsed.error : "Invalid command."}` });
          return;
        }
        const dispatched = await dispatchWorkflow(env, parsed);
        if (dispatched.ok) {
          await tgApi(env, "sendMessage", {
            ...replyBase,
            text: `Workflow started: ${parsed.label}\nWorkflow: ${parsed.workflow}`,
            reply_markup: {
              inline_keyboard: [[{ text: "Open Actions", url: dispatched.actionsUrl }]],
            },
          });
        } else {
          await tgApi(env, "sendMessage", {
            ...replyBase,
            text: `Failed to dispatch ${parsed.workflow}: ${dispatched.error}`,
          });
        }
      }
    } catch (err) {
      await tgApi(env, "sendMessage", { ...replyBase, text: `Error: ${sanitizeError(err, env)}` });
    }
  };
}
