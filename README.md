# telegram-artifact

> **Language:** **English** | [Bahasa Indonesia](README.id.md)

Standalone public repository for the **Telegram Admin Bot (Cloudflare Worker)** and **Automated Telegram News Feed Engine** serving [`tekocheng/kernel-builder`](https://github.com/tekocheng/kernel-builder) and [`tekocheng/kernelab-releases`](https://github.com/tekocheng/kernelab-releases).

Separating Telegram operations and periodic news polling from `tekocheng/kernel-builder` keeps kernel build CI logs and release history focused strictly on kernel artifacts while preserving seamless dual-repo control.

---

## Architecture

- **Dual-Repo Routing (`bot/src/core.js`)**:
  - `GH_REPO` (default: `tekocheng/kernel-builder`): all kernel build, preflight, release promotion, channel index, cleanup, and digest workflows (`build-*.yml`, `promote-release.yml`, `channel-manager.yml`, `weekly-digest.yml`, `check-updates.yml`, `auto-build.yml`, `clean-releases.yml`, `preflight.yml`, `state-backup.yml`).
  - `TELEGRAM_REPO` (default: `tekocheng/telegram-artifact`): `news-feed.yml`, `promote-kernelab.yml`, `config/news-feeds.json`, `telegram-news-state` hidden draft state, and Cloudflare Worker Cron (`17 */2 * * *`).
  - **KerneLab App Promotion (`scripts/promote_kernelab.py` + `promote-kernelab.yml`)**: verifies `SHA256SUMS.txt` on published `tekocheng/kernelab-releases` releases and uploads the signed APK directly to `TELEGRAM_CHAT_ID` with minimalist zero-emoji captions and `Releases` / `Web Hub` buttons via 1-tap `Promote to Public` DM buttons or `/promoteapp [tag|latest] [dry] [note]`.
  - `/health` automatically fetches workflow runs from both repositories and displays one unified System Health summary.
- **Self-Contained News Engine (`scripts/news_feed.py` + `scripts/news/*`)**:
  - Runs with pure Python stdlib (zero external packages, zero private-core dependency).
  - Monitors curated feeds in [`config/news-feeds.json`](config/news-feeds.json): Root Managers (`KernelSU`, `KernelSU-Next`, `SukiSU-Nova`, `BakaSU`, `ZygiskNext`, `BRENE`, `Morphe`), `Awesome Android Root`, `SUSFS`, `AOSPA` kernel commits, `LLVM` / `Slim LLVM` toolchains, `Phoronix`, `Linux Kernel.org`, `Android Security Bulletin`, and `FC Barcelona` (OOT link-preview-only).
  - Also serves as the live upstream source for the **Latest APK & Tools Directory** in the `kernel-builder` GitHub Pages Hub (`https://raw.githubusercontent.com/tekocheng/telegram-artifact/main/config/news-feeds.json`).
- **Cloudflare Worker Admin Bot (`bot/worker.js` + `bot/src/*.js`)**:
  - Deployed automatically via [`.github/workflows/deploy-bot.yml`](.github/workflows/deploy-bot.yml) onto Cloudflare Worker `tekocheng-lab` (`bot/wrangler.toml`).
  - Also hosts the **KerneLab Pro Offline Licensing API** (`bot/src/license.js`: `/api/license/config`, `/api/license/activate`, `/api/license/verify`) and Telegram admin commands (`/genkey`, `/signkey`, `/keyinfo`, `/resetkey`, `/revokekey`, `/listkeys`) with optional Cloudflare KV (`KERNELAB_LICENSES`) or automatic GitHub Draft Release (`kernelab-pro-licenses`) fallback.

---

## Detailed Guides
- **Telegram Build Bot Setup & Commands**: [English](bot/README.md) | [Bahasa Indonesia](bot/README.id.md)
- **Telegram News Feed Configuration & Feeds**: [English](docs/news-feed/README.md) | [Bahasa Indonesia](docs/news-feed/README.id.md)

---

## Required Secrets & Variables

### 1. GitHub Repository Secrets (`tekocheng/telegram-artifact` -> Settings -> Secrets and variables -> Actions)
| Name | Kind | Purpose |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Secret | Telegram Bot API token from `@BotFather`. |
| `TELEGRAM_CHAT_ID` | Secret | Main public channel/group target (used by `/announce channel` and fallback). |
| `TELEGRAM_NEWS_CHAT_ID` | Secret or Var | Dedicated public news channel/group target. |
| `TELEGRAM_ADMIN_CHAT_ID` | Secret or Var | Private admin chat for feed failure alerts and admin build action shortcuts. |
| `CLOUDFLARE_API_TOKEN` | Secret | Cloudflare Workers Edit token for `deploy-bot.yml`. |
| `CLOUDFLARE_ACCOUNT_ID` | Secret or Var | Cloudflare Account ID for `deploy-bot.yml`. |
| `NEWS_FEED_ENABLED` | Variable | Optional (`false` pauses scheduled news polling while keeping `/news` manual commands working). |
| `KERNELAB_RELEASE_REPO` | Variable | Optional public release repository for `promote-kernelab.yml` (default: `tekocheng/kernelab-releases`; private `tekocheng/kernelab` is rejected). |

### 2. Cloudflare Worker Secrets & Variables (`tekocheng-lab`)
| Name | Type | Value |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Secret | Same bot token from `@BotFather`. |
| `TELEGRAM_WEBHOOK_SECRET` | Secret | Webhook secret passed to `setWebhook`. |
| `ALLOWED_USER_IDS` | Secret | Comma-separated numeric Telegram admin user IDs. |
| `GH_TOKEN` | Secret | Fine-Grained PAT (`Actions: Read & write`, `Contents: Read & write`) scoped to **both** `tekocheng/kernel-builder` and `tekocheng/telegram-artifact`. |
| `GH_REPO` | Text *(optional)* | `tekocheng/kernel-builder` (default). |
| `TELEGRAM_REPO` | Text *(optional)* | `tekocheng/telegram-artifact` (default). |
| `NEWS_CRON_ENABLED` | Text *(optional)* | Set to `false` to pause Worker Cron only. |
| `LICENSE_ED25519_PRIVATE_KEY` | Secret *(optional)* | Ed25519 signing key (PKCS#8 DER base64 or 64-char hex seed) for KerneLab Pro offline tokens. |
| `KERNELAB_LICENSE_REPO` | Text *(optional)* | `TELEGRAM_REPO` / `tekocheng/telegram-artifact` (default repo for fallback `kernelab-pro-licenses` Draft Release asset). |
| `PRO_CONTACT_LABEL` | Text *(optional)* | Support/order contact label (default: `617373686f6c65`). |
| `PRO_PURCHASE_URL` | Text *(optional)* | Purchase/info URL (default: `https://github.com/tekocheng/kernelab-releases`). |
| `PRO_PRICE_HINT` | Text *(optional)* | Optional price hint string returned by `/api/license/config`. |

---

## Local Verification
```bash
python3 scripts/validate.py
node --check bot/worker.js && for f in bot/src/*.js; do node --check "$f"; done
python3 -m unittest discover -s tests -v
```

## License
Licensed under the **GNU General Public License v3.0 (GPL-3.0)**. See [LICENSE](LICENSE).
