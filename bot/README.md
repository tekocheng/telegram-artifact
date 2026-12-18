# Telegram Build Bot (Cloudflare Workers)

> **Language:** **English** | [Bahasa Indonesia](README.id.md)

Trigger kernel builds (`AOSPA`, `AOSP`, `Melt`, `Bouquet`), inspect `/latest` releases, `/rebuild` older releases, run `/dryrun` matrix checks, check live `/status`, view `/id`, and `/cancel` active runs directly from Telegram — **free 24/7**, no VPS, no credit card, and no KV/database required (fully stateless).

---

## Step-by-Step Setup (Works Directly from a Phone Browser)

### Step 1 — Find Your Telegram User ID
To ensure strangers cannot trigger builds on your repository, the bot only responds to numeric User IDs listed in `ALLOWED_USER_IDS`.
1. Open Telegram and message `@userinfobot` (or `@RawDataBot`).
2. Copy your numeric **Id** (e.g. `123456789`).

### Step 2 — Create a GitHub Fine-Grained PAT (Actions-Only Token)
1. Open: https://github.com/settings/personal-access-tokens/new
2. **Token name**: `kernel-builder-tg-bot`
3. **Expiration**: choose your preferred lifetime (e.g. 90 days or 1 year).
4. **Repository access**: select **Only select repositories** → pick **both** `tekocheng/kernel-builder` and `tekocheng/telegram-artifact`.
5. **Permissions → Repository permissions**:
   - **Actions** → set to **Read and write** *(required to dispatch, monitor, and cancel workflows)*.
   - **Contents** → set to **Read and write** *(recommended so `/news` sees draft state, plus `/drafts`, `/verify`, `/channel`, and `/yank`)*.
6. Click **Generate token** and copy the token starting with `github_pat_...`.

### Step 3 — Deploy the Worker on Cloudflare (Free Tier)
> **Note:** The Worker is structured as modular ES files ([`bot/worker.js`](worker.js) facade + `bot/src/*.js`), so deploy via **Actions → Deploy Telegram Bot** (below) or `wrangler deploy` rather than single-file browser paste, so Wrangler bundles every module automatically.

1. Sign in or create a free account at https://dash.cloudflare.com
2. In the sidebar, open **Compute (Workers) → Workers & Pages** and create a Worker (`tekocheng-lab` or your chosen name).
3. Configure **Secrets & Variables** below, then run **Actions → Deploy Telegram Bot** (recommended) or `npx wrangler deploy --keep-vars` from `bot/`.
4. Open your Worker URL (`https://kernel-builder-bot.<your-subdomain>.workers.dev`) in a browser — it should display:
   `kernel-builder telegram bot ok`

### Step 4 — Add Secrets & Variables in Cloudflare
1. Go back to your worker (`kernel-builder-bot`) → **Settings** → **Variables and Secrets** → **+ Add**.
2. Add these **5 entries**:

| Name | Type | Value |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | **Secret** | Bot token from `@BotFather` (can reuse your existing notification bot) |
| `TELEGRAM_WEBHOOK_SECRET` | **Secret** | Any random secret string you choose, e.g. `kb_secret_98421xYz` (letters, digits, `_`, `-`) |
| `ALLOWED_USER_IDS` | **Secret** | Your Telegram User ID from Step 1 (comma-separated for multiple admins) |
| `GH_TOKEN` | **Secret** | The `github_pat_...` token from Step 2 |
| `GH_REPO` | **Text** | `tekocheng/kernel-builder` |
| `TELEGRAM_REPO` | **Text** *(optional)* | `tekocheng/telegram-artifact` (default; hosts `news-feed.yml`, `config/news-feeds.json`, and `telegram-news-state`) |
| `LICENSE_ED25519_PRIVATE_KEY` | **Secret** *(for KerneLab Pro)* | Ed25519 signing key in PKCS#8 DER base64 (48 bytes) or 64-char hex raw 32-byte seed |
| `KERNELAB_LICENSE_REPO` | **Text** *(optional)* | `TELEGRAM_REPO` / `tekocheng/telegram-artifact` (default repo for fallback `kernelab-pro-licenses` Draft Release `licenses.json` asset when KV is not bound) |
| `PRO_CONTACT_LABEL` | **Text** *(optional)* | Support/order contact label returned by `/api/license/config` (default: `617373686f6c65`) |
| `PRO_PURCHASE_URL` | **Text** *(optional)* | Public purchase/info URL returned by `/api/license/config` (default: `https://github.com/tekocheng/kernelab-releases`) |
| `PRO_PRICE_HINT` | **Text** *(optional)* | Optional price label returned by `/api/license/config` |

*(Optional Storage Binding)*: Bind a Cloudflare KV namespace named `KERNELAB_LICENSES` in Cloudflare Dashboard if you prefer KV storage. When `KERNELAB_LICENSES` is not bound, the Worker automatically falls back to a hidden GitHub Draft Release (`tag_name: kernelab-pro-licenses`, asset `licenses.json`) in `KERNELAB_LICENSE_REPO` using `GH_TOKEN`.

3. Click **Deploy / Save**.

### Step 5 — Register the Telegram Webhook (`setWebhook`)
Run this single `curl` command (replace the 3 placeholders with your values):

```bash
curl -sS -X POST "https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/setWebhook" \
  -d "url=https://kernel-builder-bot.<your-subdomain>.workers.dev" \
  -d "secret_token=<TELEGRAM_WEBHOOK_SECRET>"
```

Expected response:
```json
{"ok":true,"result":true,"description":"Webhook was set"}
```

*(Optional)* Verify webhook status at any time:
```bash
curl -sS "https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/getWebhookInfo"
```

### Step 6 — Test in Telegram
Open a chat with your bot and try:
- `/build` — opens the interactive inline button menu (**AOSPA**, **AOSPA LKM**, **AOSP**, **Melt**, **Bouquet**, **Quick Presets**, **Ops**, **Health**, **Workflow Status**, **Latest Releases**). Tap to toggle Managers, SUSFS, NoMount, Droidspaces, LTO, Scope, Extra Kconfig presets (`bbr`, `ntsync`, `mglru`, `ntfs3`), Uname Hash, Post-Boot Tweaks (`Tweaks: OFF/ON`), and Draft Release, then tap **Start Build**.
- `/lkm [ksu|ksu-next|sukisu|bakasu|kowx|nomount-only|all] [branch=calcite|beryl|vauxite] [nomount=true|false] [ref=<sha|uname>] [draft]` — dispatches `build-aospa-lkm.yml` to compile vermagic-matched `kernelsu.ko` and/or `nomount.ko` (+ flashable NoMount metamodule ZIP).
- `/presets [id]` — 1-tap saved build profiles defined in `config/presets.json` with a confirmation screen before dispatch.
- `/ops [id]` — admin maintenance triggers (`check-updates`, `auto-build`, `cleanup-dry`, `cleanup`, `state-backup`, `digest-admin`, `digest-channel`) with two-step confirmation.
- `/health` — status summary of scheduled/maintenance workflows, remaining GitHub API core quota, and `GH_TOKEN` expiration countdown.
- `/stats [rom]` — build analytics across recent workflow runs and audited releases (success rate, average/min/max build durations, Image size delta, and ccache hit rate trends).
- `/check` — prints the on-device Termux kernel health check command (`kb-check.sh` installed automatically by AnyKernel3, with `--brief` for `/verify` and `--doctor` safe auto-fix).
- `/verify <tag> [note | --clear]` — marks a draft or published release as **Tested on device** (accepts raw pasted `kb-check.sh --brief` output and optional GitHub/Hub URLs while stripping emojis), showing a **Verified** badge in the Web Kernel Hub and `Status: Tested on device (...)` in promoted public Telegram captions.
- `/drafts` — lists pending draft and pre-release builds with 1-tap **Promote**, **Verify**, and confirmed draft-only **Delete** buttons.
- `/changelog [rom]` — fetches live upstream commits since your last release via GitHub Compare API, scores hook risk (`HIGH` / `MEDIUM` / `LOW`), and gives 1-tap **Build Now** / **Pre-Flight Guard** buttons.
- `/logs [run_id]` — inspects failed jobs, failed steps, and error annotations directly in chat (defaults to the latest failed completed run when `run_id` is omitted).
- `/latest [rom]` — shows the latest public release per ROM (or filtered by ROM) with direct ZIP download links and SHA-256.
- `/releases [rom]` — shows the 5 most recent public releases (all ROMs or filtered by ROM) with 1-tap **Rebuild** buttons backed by `reproduce.yml` and a **Diff Latest 2** button.
- `/diff [rom | tag1 tag2]` — compares the 2 latest public releases (all ROMs or per ROM) or two explicit release tags (kernel commits, Image size delta, `.config` changes, and regression alerts).
- `/status` — shows the 6 most recent workflow runs with one-tap **Cancel** buttons for active runs and **Logs** buttons for failed runs.
- `/rebuild <tag|run_id> [susfs=stable] [manager=ksu] [kconfig=...] [dry]` — triggers `reproduce.yml` to rebuild an older release/run.
- `/dryrun [rom|all] [ksu|ksu-next|sukisu|bakasu|none] [susfs=...] [kconfig=...]` — triggers `dry-run.yml` fast patch & config check.
- `/testsusfs [rom] [manager] [susfs=latest|stable] [susfs_ref=<sha>] [ksu_ref=<sha>]` — dispatches `test-susfs.yml` fast (~60s) zero-compile SUSFS patch sandbox.
- `/matrix [both|latest|stable]` — dispatches `compat-matrix.yml` fast (~2 min) ROM x Manager x SUSFS compatibility matrix.
- `/compat <uname>` — matches a pasted `uname -r` against compatible full kernel and AOSPA LKM releases, with a 1-tap button to build matching AOSPA LKM modules.
- `/promote <tag> [dry] [nopublic] [force]` — dispatches `promote-release.yml` to promote a tested draft/beta release to stable and publish its verified ZIP(s) to the public channel without rebuilding (skips already-published releases unless `force` is passed). When `draft_release=true` (or optional Repo Variable `TELEGRAM_PROMOTE_ONLY=true`), the initial ZIP is sent to Admin DM only with an automatic **Promote to Public** button (1-tap confirmation).
- `/promoteapp [tag|latest] [dry] [note]` (alias `/kernelab`) — dispatches `promote-kernelab.yml` on `tekocheng/telegram-artifact` to verify `SHA256SUMS.txt` and publish the signed KerneLab APK release from `tekocheng/kernelab-releases` directly to the public channel (`TELEGRAM_CHAT_ID`). Also triggered via 2-tap **Promote to Public** buttons attached to KerneLab Admin DM notifications (`klpromote:*`).
- `/yank <tag> [reason] [--announce] [dry]` — 2-step emergency pull returning a faulty published release back to draft (`[YANKED]`), pruning its pinned index slot, and optionally posting a channel pull advisory (see [`docs/operations/README.md`](../docs/operations/README.md)).
- `/news [check | dry [feed] | seed [feed] | force <feed> | mute <feed> | unmute <feed> | directory | repin | <feed>]` — inspects curated news feeds (`config/news-feeds.json`, state in `telegram-news-state`), mutes/unmutes individual feeds, refreshes/re-pins the **Latest APK & Tools Directory**, and triggers `news-feed.yml` (see [`docs/news-feed/README.md`](../docs/news-feed/README.md)).
- `/announce <channel|news> [--silent] <message>` — previews and confirms a clean zero-emoji broadcast announcement (GitHub and Hub URLs permitted) to either the main build channel (`TELEGRAM_CHAT_ID`) or the news channel (`TELEGRAM_NEWS_CHAT_ID`, falling back to `TELEGRAM_CHAT_ID`).
- `/id` — prints your numeric Telegram User ID (ready to paste into `TELEGRAM_ADMIN_CHAT_ID` for personal completion/failure DMs).
- `/genkey [note] [max_devices=2]` — generates a `KLAB-XXXX-XXXX-XXXX-XXXX` KerneLab Pro license key and saves it to the license store.
- `/signkey <device_hash_64hex> [note]` — creates a key pre-bound to `<device_hash>` and immediately returns a signed offline `KLAB1.<payload>.<sig>` Ed25519 token.
- `/keyinfo <key>` — shows status (`ACTIVE`/`REVOKED`/`EXPIRED`), note, bound device count/prefixes, creation timestamp, and revocation details.
- `/resetkey <key>` — clears bound device hashes so the buyer can move their license to a new phone.
- `/revokekey <key> [reason]` — marks a license key revoked with timestamp and reason.
- `/listkeys` — compact summary of total/active/bound/revoked keys plus the latest 15 entries.
- `/aospa ksu susfs=stable nomount=stable droidspaces lto=full kconfig=ntsync,mglru [tweaks]` — instant AOSPA dispatch.
- `/aosp evolutionx ksu-next susfs=stable scope=image-only` — instant AOSP dispatch.
- `/melt susfs=stable kconfig=ntsync` or `/bouquet` — instant Pzqqt dispatch.

---

## KerneLab Pro License HTTP API
Public endpoints served by the same Worker (no Telegram webhook secret required):
- `GET /api/license/config`: returns `{ ok, contact_label, purchase_url, price_hint, max_devices_default }`.
- `POST /api/license/activate`: validates `{ license_key, device_hash, app_version }`, checks revocation/expiry and device quota (idempotent on the same `device_hash`), binds new devices, and returns `{ ok, token, tier, key_masked, bound_devices, max_devices, issued_at, expires_at }` signed with Ed25519 (`KLAB1.<b64url(payload)>.<b64url(sig)>`).
- `POST /api/license/verify`: validates `{ license_key, device_hash }` (or `{ token, device_hash }` with a `KLAB1...` offline token for silent background re-verification) and returns `{ ok, active, revoked, bound, bound_devices, max_devices, reason }`.

---

## Architecture (`bot/src/`)
- [`bot/worker.js`](worker.js): facade entrypoint, build catalog arrays/presets (`DEVICES`, `AOSP_SOURCES`, `MANAGERS`, `LKM_VARIANTS`, `BUILD_PRESETS`), quick-command parsers, interactive menu state, pure factory dependency injection (`createReleasesDiff`, `createOpsHealth`, `createChangelog`, `createCron`, `createLicenseManager`, `createHandlers` — zero mutable singleton state), and Cloudflare `fetch` / `scheduled` exports.
- `bot/src/core.js`: webhook secret check, user allowlist, secret redaction, formatting helpers, `ghFetch`, `tgApi`, and workflow dispatch.
- `bot/src/license.js`: KerneLab Pro Ed25519 token signer, `/api/license/*` HTTP endpoints, KV + GitHub Draft Release (`kernelab-pro-licenses` / `licenses.json`) storage, soft rate limiting, and `/genkey`..`/listkeys` admin commands (`createLicenseManager` factory).
- `bot/src/ops_health.js`: `/ops`, `/health` (including `GH_TOKEN` expiration), `/logs`, `/stats`, `/queue`, `/rollback`, `/status`, and `/check` (`createOpsHealth` factory).
- `bot/src/releases_diff.js`: `/latest`, `/releases`, `/diff`, `/compat`, `/verify`, and `/drafts` (`createReleasesDiff` factory).
- `bot/src/channel_news.js`: `/channel`, `/news`, `/announce`, `/yank`, `/editcaption`, `/pinindex`, `/promote`, and `/promoteapp`.
- `bot/src/changelog.js`: `/changelog` upstream Compare inspector and hook risk classifier (`createChangelog` factory).
- `bot/src/handlers.js`, `bot/src/handlers_commands.js`, `bot/src/handlers_callbacks_ops.js`, `bot/src/handlers_callbacks_build.js`: thin handler composer plus modular routers for slash commands, ops/channel/news callbacks, and build/release/diff/draft callbacks.
- `bot/src/cron.js`: scheduled news/token-alert cron runner (`createCron` factory).

## Auto-Deploy via GitHub Actions (No Copy-Paste Required)
Instead of editing code manually in a mobile browser, `.github/workflows/deploy-bot.yml` automatically validates and deploys the bundled Worker (`bot/worker.js` + `bot/src/*.js`) whenever files under `bot/` change on `main` (or when triggered manually under **Actions → Deploy Telegram Bot**). Existing Cloudflare Secrets and Variables are preserved via `--keep-vars`.

1. **Create a Cloudflare API Token**:
   - Open https://dash.cloudflare.com/profile/api-tokens → **Create Token**.
   - Pick the **Edit Cloudflare Workers** template (`Account → Workers Scripts: Edit`).
   - Under **Account Resources**, select your Cloudflare account → **Continue to summary → Create Token**, then copy the token.
2. **Copy your Cloudflare Account ID**:
   - Open **Workers & Pages** in Cloudflare Dashboard — the 32-character hex ID in the page URL (`dash.cloudflare.com/<ACCOUNT_ID>/workers-and-pages`) or right sidebar is your `CLOUDFLARE_ACCOUNT_ID`.
3. **Add GitHub Repository Secrets** (**Settings → Secrets and variables → Actions → Secrets**):
   - `CLOUDFLARE_API_TOKEN` = the token from step 1.
   - `CLOUDFLARE_ACCOUNT_ID` = the 32-character Account ID from step 2 *(can also be stored as a Variable)*.
   - *(Optional Variable)* `CLOUDFLARE_WORKER_NAME` = your Cloudflare Worker name if different from `name` in `bot/wrangler.toml`.
4. **Run once** via **Actions → Deploy Telegram Bot → Run workflow** (or push a change to `bot/worker.js`).
5. **Automatic News Cron Trigger**: Deploying with `wrangler` also registers Cloudflare Cron Trigger `17 */2 * * *` from `bot/wrangler.toml` (`[triggers]`) so `news-feed.yml` runs reliably every 2 hours even when GitHub's native scheduler queues at `:00`. Set `NEWS_CRON_ENABLED=false` in Cloudflare Worker Variables to pause the Worker cron alone, or `NEWS_FEED_ENABLED=false` in GitHub Repository Variables to pause both Cloudflare and GitHub schedules (see [`docs/news-feed/README.md`](../docs/news-feed/README.md)).

---

## Optional CLI Deployment (`wrangler`)
If you prefer deploying from a terminal:
```bash
cd bot
npx wrangler login
npx wrangler secret put TELEGRAM_BOT_TOKEN
npx wrangler secret put TELEGRAM_WEBHOOK_SECRET
npx wrangler secret put ALLOWED_USER_IDS
npx wrangler secret put GH_TOKEN
npx wrangler deploy --keep-vars
```

## Troubleshooting
- **Bot does not reply at all**:
  - Verify `ALLOWED_USER_IDS` in Cloudflare exactly matches your numeric Telegram User ID.
  - Run `getWebhookInfo` — confirm `url` matches your Worker URL and `last_error_message` is empty.
- **`HTTP 403` when tapping Start Build, `/latest`, `/drafts`, or `/verify`**:
  - Make sure `GH_TOKEN` has **Actions: Read and write** (plus **Contents: Read-only** for private repos, or **Contents: Read and write** if using `/drafts` listing/delete or `/verify`) on `GH_REPO`.
- **`HTTP 422` when dispatching**:
  - Make sure the branch set in `GH_REF` (default `main`) has the latest workflow files (`build-aospa.yml`, `build-aosp.yml`, `build-pzqqt.yml`, `reproduce.yml`, `dry-run.yml`).
