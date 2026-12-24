# Telegram News Feed Guide

> **Language:** **English** · [Bahasa Indonesia](README.id.md)

The **Telegram News Feed** (`.github/workflows/news-feed.yml`, powered by `scripts/news_feed.py` and configured in `config/news-feeds.json` inside `tekocheng/telegram-artifact`) automatically monitors upstream root managers, toolchains, SUSFS commits, AOSPA kernel commits, upstream CI builds, Linux kernel releases, Linux kernel news, Android Security Bulletins, and curated OOT news, then publishes clean minimalist HTML updates to Telegram.

---

## Core Design & Safety Rules

- **Zero emojis & permitted public links**: All outbound channel messages strip emojis cleanly while preserving upstream release/commit/download links as well as repository `Releases` and `Hub` links (`Run Logs` and CI ops alerts remain strictly private to `TELEGRAM_ADMIN_CHAT_ID`).
- **Anti-backfill & cold-start protection (`telegram-news-state`)**: Deduplication state is stored in a hidden draft GitHub Release tagged `telegram-news-state`. First-time feeds are seeded quietly without flooding historical releases or commits, and `per_page` expansions never backfill older items behind already-seen items.
- **Burst commit grouping (`group_commits: true`)**: When multiple GitHub commits land in a single poll window (such as upstream rebases or multi-patch pushes), `github_commits` bundles them into a single concise digest (up to `max_commits_per_post`, default `8`) with a GitHub `/compare/...` link instead of spamming one message per commit.
- **Delivery failure safety**: If Telegram delivery fails, `seen_ids` is left unchanged so missed posts or grouped commits are retried cleanly on the next run.
- **Forum & release-index safety**: Refreshing/re-pinning the **Latest APK & Tools Directory** edits the existing directory message in place and only calls `pinChatMessage` when creating/recreating that message. It **never** calls `unpinAllChatMessages`, so your pinned **Latest Releases Index** in a shared channel stays intact.

---

## Dual Scheduling Architecture (Reliable Cron + Backup)

GitHub Actions' native `schedule` event runs on best-effort queues and can delay or drop jobs around top-of-the-hour UTC peaks (`00:00 UTC`, `02:00 UTC`, etc.). To avoid missed runs, news polling uses a two-layer trigger:

| Layer | Where Configured | Schedule (UTC) | Role | Deduplication & Pause Controls |
| --- | --- | --- | --- | --- |
| **Primary** | `bot/wrangler.toml` (`[triggers]`) + `bot/worker.js` (`scheduled`) | `17 */2 * * *` (every 2 h at `:17` past even UTC hours) | Cloudflare Worker invokes `workflow_dispatch` on `news-feed.yml` with `scheduled_trigger=true` | Skips if a `news-feed.yml` run is active or succeeded within 15 min; honors `NEWS_FEED_ENABLED=false` (GitHub Var) and `NEWS_CRON_ENABLED=false` (Worker Var) |
| **Backup** | `.github/workflows/news-feed.yml` (`on.schedule`) | `47 */4 * * *` (off-peak every 4 h at `:47`) | Native GitHub Actions fallback if Worker Cron is not deployed yet | Honors `NEWS_FEED_ENABLED=false` (GitHub Var) |

### Pausing Automated News Without Breaking Manual Commands
- Set GitHub Repository Variable `NEWS_FEED_ENABLED` = `false` under **Settings -> Secrets and variables -> Actions -> Variables**. Both Cloudflare Worker Cron (`scheduled_trigger=true`) and GitHub Actions `schedule` will skip immediately, while manual runs and `/news` bot commands continue to work normally.
- Alternatively, set `NEWS_CRON_ENABLED` = `false` in Cloudflare Worker **Variables and Secrets** to pause only the Cloudflare trigger while keeping `GH_TOKEN` active for slash commands.

---

## Secrets & Repository Variables

### GitHub Repository Settings (`Settings -> Secrets and variables -> Actions`)
| Name | Kind | Required | Behavior |
| --- | --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Secret | Yes | Bot token used to publish feed updates, Tools Directory, and `/announce` broadcasts. |
| `TELEGRAM_CHAT_ID` | Secret | Yes *(unless `TELEGRAM_NEWS_CHAT_ID` is set)* | Default public channel/group (supports comma-separated targets and `:<topic_id>`). |
| `TELEGRAM_TOPIC_ID` | Secret or Variable | No | Default forum `message_thread_id` for `TELEGRAM_CHAT_ID`. |
| `TELEGRAM_NEWS_CHAT_ID` | Secret or Variable | No | Dedicated news channel/group. When unset, posts go to `TELEGRAM_CHAT_ID`. |
| `TELEGRAM_NEWS_TOPIC_ID` | Secret or Variable | No | Forum topic ID applied **only** when `TELEGRAM_NEWS_CHAT_ID` is set (never leaks `TELEGRAM_TOPIC_ID` across channels). |
| `NEWS_FEED_ENABLED` | Variable | No | Set to `false` to pause scheduled polling while keeping manual `/news` triggers functional. |

### Shared Channel Mode (`TELEGRAM_NEWS_CHAT_ID` unset)
If you post kernel build ZIPs and news updates to the same `TELEGRAM_CHAT_ID`:
- Feed posts never call `unpinAllChatMessages`, so your pinned `Latest Releases Index` stays pinned.
- `Latest APK & Tools Directory` uses a single pinned message edited in place whenever any tracked tool version changes.
- `respect_quiet_hours: true` and `group_commits: true` keep high-volume feeds (`aospa-kernel`, `phoronix-linux`, `kernel-org`, `pzqqt-marble-ci`, `android-security`) unobtrusive.

### Cloudflare Worker Bindings
The Worker Cron uses the same `GH_TOKEN` (`Actions: Read and write`), `GH_REPO` (default `tekocheng/kernel-builder`), and optional `GH_REF` (default `main`) already configured for the Telegram Bot (see `bot/README.md`), plus optional `NEWS_CRON_ENABLED=false`.

---

## Active Feeds (`config/news-feeds.json`)

| ID | Type | Source / Branch | Directory | Quiet Hours | Notes |
| --- | --- | --- | --- | --- | --- |
| `llvm` | `github_release` | `llvm/llvm-project` | Yes | No | Excludes `-rc`/`-init`/`alpha`/`beta`, adds Slim LLVM mirror link. |
| `kernelsu` | `github_release` | `tiann/KernelSU` | Yes | No | Highlights `.apk` download + file size. |
| `kernelsu-next` | `github_release` | `KernelSU-Next/KernelSU-Next` | Yes | No | Highlights `.apk` download + file size. |
| `sukisu-nova` | `github_release` | `SukiSU-Nova/SukiSU-Nova` | Yes | No | Filters universal/arm64-v8a APK. |
| `bakasu` | `github_release` | `Baka-SU/BakaSU` | Yes | No | Includes pre-releases (`include_prerelease: true`). |
| `nomount` | `github_release` | `maxsteeel/nomount` | Yes | No | Official NoMount release tracker. |
| `droidspaces` | `github_release` | `ravindu644/Droidspaces-OSS` | Yes | No | Highlights universal APK. |
| `rezygisk` | `github_release` | `PerformanC/ReZygisk` | Yes | No | Zigisk module release assets. |
| `playintegrityfork` | `github_release` | `osm0sis/PlayIntegrityFork` | Yes | No | Play Integrity Fork module assets. |
| `magisk` | `github_release` | `topjohnwu/Magisk` | Yes | No | Matches `^Magisk-v.*\.apk$`. |
| `apatch` | `github_release` | `bmax121/APatch` | Yes | No | Matches release APK assets. |
| `susfs-510` | `gitlab_commits` | `simonpunk/susfs4ksu` (`gki-android12-5.10`) | No | No | Tracks SUSFS 5.10 commit stream. |
| `susfs-66` | `gitlab_commits` | `simonpunk/susfs4ksu` (`gki-android15-6.6`) | No | No | Tracks SUSFS 6.6 commit stream (`admin_build_actions`). |
| `aospa-kernel` | `github_commits` | `aospa-shadedark/android_kernel_xiaomi_sm8450` (`calcite`) | No | Yes | Groups burst pushes into 1 digest with compare link + Admin 1-tap buttons. |
| `aospa-modules` | `github_commits` | `aospa-shadedark/android_kernel_xiaomi_sm8450-modules` (`calcite`) | No | Yes | Tracks AOSPA sm8450 modules commits with burst grouping. |
| `evox-66` | `github_commits` | `Evolution-X-Devices/kernel_xiaomi_sm8450` (`cnb-6.6`) | No | Yes | Tracks Evolution X 6.6 kernel commits with burst grouping. |
| `pixelos-66` | `github_commits` | `tgiraud2007/android_kernel_xiaomi_sm8450-6.6` (`seventeen`) | No | Yes | Tracks PixelOS 6.6 kernel commits with burst grouping. |
| `bianca-66` | `github_commits` | `nekoshirro/platform_kernel_xiaomi_marble` (`17-6.6`) | No | Yes | Tracks Bianca Project AOSPA 6.6 kernel commits with burst grouping. |
| `pzqqt-marble-ci` | `github_actions` | `Pzqqt/android_kernel_xiaomi_marble` (`.github/workflows/build.yml`) | No | Yes | Tracks successful CI runs with duration & artifacts. |
| `phoronix-linux` | `rss` | `https://www.phoronix.com/rss.php` | No | Yes | Keyword-filtered Linux/kernel news with caption-safe image preview. |
| `kernel-org` | `rss` | `https://www.kernel.org/feeds/kdist.xml` | No | Yes | Branch-aware mainline/stable/5.10/6.6/6.12 kernel releases. |
| `android-security` | `asb` | `https://source.android.com/docs/security/bulletin/asb-overview` | No | Yes | Monthly Android Security Bulletin tracker. |
| `zygisk-next` | `github_release` | `Dr-TSNG/ZygiskNext` | Yes | No | Tracks Zygisk Next releases and module assets. |
| `brene` | `github_release` | `rrr333nnn333/BRENE` | Yes | No | Tracks BRENE root/SUSFS helper releases. |
| `morphe-manager` | `github_release` | `morpheapp/morphe-manager` | Yes | No | Stable releases only (`include_prerelease: false`); highlights `.apk`. |
| `morphe-patches` | `github_release` | `morpheapp/morphe-patches` | Yes | No | Stable patches releases (`include_prerelease: false`). |
| `microg-re` | `github_release` | `morpheapp/MicroG-RE` | Yes | No | Stable releases only (`include_prerelease: false`); highlights `icon-arm64-v8a.apk`. |
| `awesome-android-root` | `github_release` | `awesome-android-root/awesome-android-root` | No | No | Extracts release highlights (`include_highlights: true`) and links `awesome-android-root.xyz`. |
| `fc-barcelona` | `rss` | `https://feeds.bbci.co.uk/sport/football/teams/barcelona/rss.xml` | No | Yes | BBC Sport FC Barcelona off-topic football updates (`#FCBarcelona #OOT`, `link_preview_only: true` for compact small link preview without full-size `sendPhoto`). |

---

## Configuration Schema (`config/news-feeds.json`)

### Top-Level `defaults`
- `max_posts_per_run` *(positive int, default `2`)*: Maximum posts emitted per feed in a single poll (global cap across all feeds in one run is `8`).
- `auto_directory` *(bool, default `true`)*: Keep the pinned Tools Directory synchronized automatically whenever a `directory: true` feed updates.
- `directory_title` *(non-empty string)*: Header shown at the top of the pinned directory post (`Latest APK & Tools Directory`).
- `directory_topic_id` *(optional numeric string `""`)*: Override forum `message_thread_id` specifically for the pinned directory message.
- `quiet_hours` *(object)*:
  - `enabled` *(bool)*
  - `tz_offset_hours` *(int `-12..14`, default `7` for UTC+7 / WIB)*
  - `start_hour`, `end_hour` *(int `0..23`, e.g. `23` to `7` = `23:00–07:00 UTC+7`)* — feeds with `respect_quiet_hours: true` send with `disable_notification: true` during this window.

### Per-Feed Fields & Supported Adapters
Every feed requires:
- `id`: lowercase slug matching `^[a-z0-9][a-z0-9-]{0,31}$` (kept <= 32 chars so Telegram inline `callback_data` never hits the 64-byte limit).
- `type`: one of `github_release`, `github_commits`, `gitlab_commits`, `github_actions`, `rss`, `asb`.
- `title`: display title string.
- `enabled`: boolean (`true` / `false`).

Optional common fields: `hashtags` (`["#Tag"]`), `directory` (`bool`, releases only), `respect_quiet_hours` (`bool`), `topic_id` (`""` or numeric string), `max_posts_per_run` (`int > 0`), `admin_build_actions` (array of 1-tap Admin DM actions: `build-aospa`, `build-aospa-lkm`, `build-evox`, `preflight-aospa`, `preflight-evox`, `preflight-pixelos`, `preflight-bianca`, `check-updates`).

Adapter-specific options:
- **`github_release`**: `repo` (`owner/repo`), `include_prerelease`, `highlight_apk`, `apk_regex`, `assets_inline_max`, `include_highlights` (`bool`), `highlights_max_lines` (`int > 0`), `tag_include_regex`, `tag_exclude_regex`, `tag_display_strip_prefix`, `tag_display_prefix`, `extra_links` (`[{label, text, url}]`).
- **`github_commits`**: `repo` (`owner/repo`), `branch` (non-empty string), `group_commits` (`bool`, default `true`), `max_commits_per_post` (`int > 0`, capped at `15`, default `8`).
- **`gitlab_commits`**: `repo` (GitLab path like `simonpunk/susfs4ksu`), `branch` (non-empty string).
- **`github_actions`**: `repo` (`owner/repo`), `conclusions` (`["success"]`), `workflows`, `branches`, `branch_hashtags` (`{branch: ["#Tag"]}`).
- **`rss`**: `url`, `format_style` (`""` or `"kernel_org"`), `subtitle`, `include_keywords`, `exclude_keywords`.
- **`asb`**: `url`.

#### Example: Adding Another GitHub Commit Feed (e.g. AOSPA Modules)
Append one JSON object to `feeds` in `config/news-feeds.json`:

```json
{
  "id": "aospa-modules",
  "type": "github_commits",
  "repo": "aospa-shadedark/android_kernel_xiaomi_sm8450-modules",
  "branch": "calcite",
  "title": "AOSPA Modules Update",
  "enabled": true,
  "respect_quiet_hours": true,
  "group_commits": true,
  "hashtags": ["#AOSPA", "#Modules", "#marble"],
  "max_posts_per_run": 1
}
```

Wait until you commit/push or run `/news seed aospa-modules` (otherwise cold-start auto-seeds on its next scheduled poll without flooding old commits).

---

## Managing via Telegram Bot & GitHub CLI

### Bot Slash Commands (`ALLOWED_USER_IDS` admins only)
- `/news` — inspect overview of all 28 feeds, mute status, Tools Directory pin status, draft-permission diagnostics, and tap-through inline controls.
- `/news <feed>` — open feed detail card (**Check Feed**, **Dry Run**, **Force Post Latest**, **Mute/Unmute**, **Seed Feed**).
- `/news check [feed]` — live poll now across all active feeds (or one feed).
- `/news dry [feed]` — safe preview in Actions Step Summary without posting or editing `telegram-news-state`.
- `/news seed [feed]` — record latest upstream items into state without posting to Telegram.
- `/news force <feed>` — immediately publish the latest upstream item for `<feed>` even if already seen.
- `/news mute <feed>` / `/news unmute <feed>` — pause/resume an individual feed cleanly without editing git.
- `/news directory` / `/news repin [dry]` — force-refresh or recreate & re-pin the **Latest APK & Tools Directory** message.
- `/announce <channel|news> [--silent] <message>` — two-step confirmation preview to broadcast a clean zero-emoji notice to your build channel (`TELEGRAM_CHAT_ID`) or news channel (`TELEGRAM_NEWS_CHAT_ID`, falling back to `TELEGRAM_CHAT_ID`).

### GitHub CLI Examples
```bash
# Preview a single feed (safe dry-run)
gh workflow run news-feed.yml -R tekocheng/kernel-builder \
  -f action=poll -f feed_id=aospa-kernel -f dry_run=true

# Seed a newly added feed without posting historical commits
gh workflow run news-feed.yml -R tekocheng/kernel-builder \
  -f action=poll -f feed_id=aospa-kernel -f seed_only=true

# Mute or unmute a feed
gh workflow run news-feed.yml -R tekocheng/kernel-builder \
  -f action=mute -f feed_id=phoronix-linux
```

---

## Validation, Unit Tests & Troubleshooting

- Schema checks run automatically in CI (`Validate Builder` -> `scripts/validate.py` -> `validate_news_feeds`) and unit tests live in `tests/test_news_feed.py`.
- Worker cron tests live in `tests/test_news_feed.py` (`TestNewsFeedBotWorker`) and `tests/test_telegram_bot_worker.py` (`bot/wrangler.toml` + `bot/worker.js`).

Common issues:
- **Consecutive error alert & Web Hub tab**: When any feed fails 3 polls in a row, an Admin DM alert is sent once until that feed recovers. The **Web Kernel Hub** also provides a live **Tools & APKs** tab backed by `config/news-feeds.json`. See [`docs/operations/README.md`](../operations/README.md) for Token Watchdog, State Backup/Restore, and `/yank`.
- **`Telegram News Feed skipped` in workflow logs**: Neither `TELEGRAM_NEWS_CHAT_ID` nor `TELEGRAM_CHAT_ID` (or `TELEGRAM_BOT_TOKEN`) is configured in GitHub Secrets.
- **`/news` shows `draft state hidden` / `unseeded`**: Your Cloudflare Worker `GH_TOKEN` lacks `Contents: Read and write`, so GitHub hides draft `telegram-news-state`. Grant **Contents: Read and write** on `GH_TOKEN` and tap Refresh.
- **No scheduled runs appearing on GitHub Actions**: Check **Deploy Telegram Bot** (`deploy-bot.yml`) has run cleanly with `CLOUDFLARE_API_TOKEN` & `CLOUDFLARE_ACCOUNT_ID` so Cloudflare Worker Cron `17 */2 * * *` is deployed, and verify `NEWS_FEED_ENABLED` (GitHub Var) and `NEWS_CRON_ENABLED` (Cloudflare Var) are not set to `false`.
- **Feed suddenly muted or stopped posting**: Run `/news` or `/news <feed>` in Telegram to verify `last_error`, `muted` status, or per-feed `enabled` flag.
- **Pinned Tools Directory disappeared in Telegram**: Run `/news repin` (or `action=repin-directory`) to recreate and re-pin it in place without touching your `Latest Releases Index` pin.
