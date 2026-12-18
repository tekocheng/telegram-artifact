# telegram-artifact

> **Bahasa:** [English](README.md) | **Bahasa Indonesia**

Repositori publik terpisah untuk **Telegram Admin Bot (Cloudflare Worker)** dan **Mesin Berita Otomatis Telegram (News Feed)** pendamping [`tekocheng/kernel-builder`](https://github.com/tekocheng/kernel-builder) dan [`tekocheng/kernelab-releases`](https://github.com/tekocheng/kernelab-releases).

Pemisahan operasional bot dan polling berita berkala dari `tekocheng/kernel-builder` menjaga tab GitHub Actions serta daftar Releases `kernel-builder` tetap bersih khusus untuk build kernel, sementara seluruh perintah bot tetap berfungsi penuh lintas repo.

---

## Arsitektur

- **Routing Dual-Repo (`bot/src/core.js`)**:
  - `GH_REPO` (default: `tekocheng/kernel-builder`): seluruh workflow build kernel, preflight, promote release, channel index, cleanup, dan digest (`build-*.yml`, `promote-release.yml`, `channel-manager.yml`, `weekly-digest.yml`, `check-updates.yml`, `auto-build.yml`, `clean-releases.yml`, `preflight.yml`, `state-backup.yml`).
  - `TELEGRAM_REPO` (default: `tekocheng/telegram-artifact`): `news-feed.yml`, `promote-kernelab.yml`, `config/news-feeds.json`, draft state `telegram-news-state`, serta Cloudflare Worker Cron (`17 */2 * * *`).
  - **Promote Rilis KerneLab (`scripts/promote_kernelab.py` + `promote-kernelab.yml`)**: memverifikasi `SHA256SUMS.txt` rilis `tekocheng/kernelab-releases` lalu meng-upload APK signed langsung ke `TELEGRAM_CHAT_ID` dengan caption minimalis tanpa emoji dan tombol `Releases` / `Web Hub` lewat tombol 1-tap `Promote to Public` di DM Admin atau perintah `/promoteapp [tag|latest] [dry] [note]`.
  - Perintah `/health` otomatis menggabungkan status workflow dari kedua repositori dalam satu tampilan ringkas.
- **Mesin Berita Mandiri (`scripts/news_feed.py` + `scripts/news/*`)**:
  - Berjalan dengan Python stdlib murni (tanpa dependensi eksternal dan tanpa bergantung pada private core).
  - Memantau sumber terkurasi di [`config/news-feeds.json`](config/news-feeds.json): Root Manager (`KernelSU`, `KernelSU-Next`, `SukiSU-Nova`, `BakaSU`, `ZygiskNext`, `BRENE`, `Morphe`), `Awesome Android Root`, `SUSFS`, commit kernel `AOSPA`, toolchain `LLVM` / `Slim LLVM`, `Phoronix`, `Linux Kernel.org`, `Android Security Bulletin`, dan `FC Barcelona` (OOT mode link-preview minimalis).
  - Juga menjadi sumber live untuk **Latest APK & Tools Directory** di GitHub Pages Hub `kernel-builder` (`https://raw.githubusercontent.com/tekocheng/telegram-artifact/main/config/news-feeds.json`).
- **Cloudflare Worker Admin Bot (`bot/worker.js` + `bot/src/*.js`)**:
  - Di-deploy otomatis lewat [`.github/workflows/deploy-bot.yml`](.github/workflows/deploy-bot.yml) ke Cloudflare Worker `tekocheng-lab` (`bot/wrangler.toml`).
  - Juga melayani **API Lisensi Offline KerneLab Pro** (`bot/src/license.js`: `/api/license/config`, `/api/license/activate`, `/api/license/verify`) dan perintah admin Telegram (`/genkey`, `/signkey`, `/keyinfo`, `/resetkey`, `/revokekey`, `/listkeys`) dengan penyimpanan Cloudflare KV opsional (`KERNELAB_LICENSES`) atau fallback otomatis GitHub Draft Release (`kernelab-pro-licenses`).

---

## Panduan Lengkap
- **Pengaturan & Perintah Telegram Build Bot**: [English](bot/README.md) | [Bahasa Indonesia](bot/README.id.md)
- **Konfigurasi & Daftar Sumber News Feed**: [English](docs/news-feed/README.md) | [Bahasa Indonesia](docs/news-feed/README.id.md)

---

## Secrets & Variables yang Dibutuhkan

### 1. GitHub Repository Secrets (`tekocheng/telegram-artifact` -> Settings -> Secrets and variables -> Actions)
| Nama | Tipe | Fungsi |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Secret | Token bot Telegram dari `@BotFather`. |
| `TELEGRAM_CHAT_ID` | Secret | Channel/grup publik utama (untuk `/announce channel` dan fallback). |
| `TELEGRAM_NEWS_CHAT_ID` | Secret / Var | Channel/grup khusus berita. |
| `TELEGRAM_ADMIN_CHAT_ID` | Secret / Var | Chat admin privat untuk peringatan error feed dan tombol cepat aksi build. |
| `CLOUDFLARE_API_TOKEN` | Secret | Token Cloudflare Workers Edit untuk `deploy-bot.yml`. |
| `CLOUDFLARE_ACCOUNT_ID` | Secret / Var | Account ID Cloudflare untuk `deploy-bot.yml`. |
| `NEWS_FEED_ENABLED` | Variable | Opsional (`false` untuk menjeda cron otomatis tanpa mematikan perintah `/news` manual). |
| `KERNELAB_RELEASE_REPO` | Variable | Opsional repo rilis publik untuk `promote-kernelab.yml` (default: `tekocheng/kernelab-releases`; repo privat `tekocheng/kernelab` ditolak). |

### 2. Cloudflare Worker Secrets & Variables (`tekocheng-lab`)
| Nama | Tipe | Nilai |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Secret | Token bot yang sama dari `@BotFather`. |
| `TELEGRAM_WEBHOOK_SECRET` | Secret | Rahasia webhook yang didaftarkan pada `setWebhook`. |
| `ALLOWED_USER_IDS` | Secret | Daftar User ID Telegram admin (pisahkan koma jika lebih dari satu). |
| `GH_TOKEN` | Secret | Fine-Grained PAT (`Actions: Read & write`, `Contents: Read & write`) dengan akses ke **kedua repo**: `tekocheng/kernel-builder` dan `tekocheng/telegram-artifact`. |
| `GH_REPO` | Text *(opsional)* | `tekocheng/kernel-builder` (default). |
| `TELEGRAM_REPO` | Text *(opsional)* | `tekocheng/telegram-artifact` (default). |
| `NEWS_CRON_ENABLED` | Text *(opsional)* | Isi `false` untuk menjeda Worker Cron saja. |
| `LICENSE_ED25519_PRIVATE_KEY` | Secret *(opsional)* | Kunci privat Ed25519 (PKCS#8 DER base64 atau seed 64-char hex) untuk token offline KerneLab Pro. |
| `KERNELAB_LICENSE_REPO` | Text *(opsional)* | `TELEGRAM_REPO` / `tekocheng/telegram-artifact` (repo default fallback Draft Release `kernelab-pro-licenses`). |
| `PRO_CONTACT_LABEL` | Text *(opsional)* | Label kontak dukungan/pembelian (default: `617373686f6c65`). |
| `PRO_PURCHASE_URL` | Text *(opsional)* | Tautan pembelian/info (default: `https://github.com/tekocheng/kernelab-releases`). |
| `PRO_PRICE_HINT` | Text *(opsional)* | Keterangan harga opsional pada `/api/license/config`. |

---

## Verifikasi Lokal
```bash
python3 scripts/validate.py
node --check bot/worker.js && for f in bot/src/*.js; do node --check "$f"; done
python3 -m unittest discover -s tests -v
```

## Lisensi
Berlisensi **GNU General Public License v3.0 (GPL-3.0)**. Lihat [LICENSE](LICENSE).
