/**
 * Thin Telegram webhook command and inline callback composer.
 */

import { isAllowedUser, sanitizeError, tgApi } from "./core.js";
import { createChangelog } from "./changelog.js";
import { createLicenseManager } from "./license.js";
import { createOpsHealth } from "./ops_health.js";
import { createReleasesDiff } from "./releases_diff.js";
import { createMessageHandler } from "./handlers_commands.js";
import { createOpsCallbackHandler } from "./handlers_callbacks_ops.js";
import { createBuildCallbackHandler } from "./handlers_callbacks_build.js";

export function createHandlers(deps) {
  const wired = {
    ...deps,
    releasesDiff: deps.releasesDiff || createReleasesDiff(),
    opsHealth: deps.opsHealth || createOpsHealth(),
    changelog: deps.changelog || createChangelog(),
    licenseManager: deps.licenseManager || createLicenseManager(),
  };

  const handleMessage = createMessageHandler(wired);
  const handleOpsCallback = createOpsCallbackHandler(wired);
  const handleBuildCallback = createBuildCallbackHandler(wired);

  async function handleCallback(cb, env) {
    const fromId = cb.from && cb.from.id;
    if (!isAllowedUser(fromId, env)) {
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id, text: "Unauthorized", show_alert: false });
      return;
    }

    const data = String(cb.data || "");
    const msg = cb.message;
    if (!msg || !msg.chat) {
      await tgApi(env, "answerCallbackQuery", { callback_query_id: cb.id });
      return;
    }

    const editBase = {
      chat_id: msg.chat.id,
      message_id: msg.message_id,
      disable_web_page_preview: true,
    };

    try {
      const ctx = { data, msg, editBase };
      if (await handleOpsCallback(cb, env, ctx)) return;
      if (await handleBuildCallback(cb, env, ctx)) return;
      await tgApi(env, "answerCallbackQuery", {
        callback_query_id: cb.id,
        text: "Action unavailable or expired.",
        show_alert: false,
      });
    } catch (err) {
      await tgApi(env, "answerCallbackQuery", {
        callback_query_id: cb.id,
        text: `Error: ${sanitizeError(err, env)}`.slice(0, 190),
        show_alert: true,
      });
    }
  }

  return { handleMessage, handleCallback };
}
