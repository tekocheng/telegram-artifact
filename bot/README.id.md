# Telegram Build Bot (Cloudflare Workers)

> **Bahasa:** [English](README.md) | **Bahasa Indonesia**

Jalankan build kernel (`AOSPA`, `AOSP`, `Melt`, `Bouquet`), cek `/latest` release, `/rebuild` rilis lama, jalankan `/dryrun` matriks, pantau `/status`, cek `/id`, dan `/cancel` workflow langsung dari Telegram — **gratis 24/7**, tanpa VPS, tanpa kartu kredit, dan tanpa database tambahan (stateless).

---

## Panduan Setup Lengkap (Bisa Langsung dari Browser HP)

### Langkah 1 — Cari Telegram User ID Kamu
Supaya orang lain tidak bisa memicu build di repo kamu, bot hanya merespons User ID yang terdaftar di `ALLOWED_USER_IDS`.
1. Buka Telegram, chat bot `@userinfobot` (atau `@RawDataBot`).
2. Salin angka **Id** kamu (contoh: `123456789`).

### Langkah 2 — Buat GitHub Fine-Grained PAT (Token Khusus Actions)
1. Buka: https://github.com/settings/personal-access-tokens/new
2. Isi **Token name**: `kernel-builder-tg-bot`
3. **Expiration**: pilih sesuai keinginan (misal 90 hari atau 1 tahun).
4. **Repository access**: pilih **Only select repositories** → centang **keduanya**: `tekocheng/kernel-builder` dan `tekocheng/telegram-artifact`.
5. **Permissions → Repository permissions**:
   - **Actions** → pilih **Read and write** *(wajib untuk menjalankan, memantau, dan membatalkan workflow)*.
   - **Contents** → pilih **Read and write** *(disarankan agar `/news` bisa membaca draft state serta membuka fitur `/drafts`, `/verify`, `/channel`, dan `/yank`)*.
6. Klik **Generate token** lalu salin token yang diawali `github_pat_...`.

### Langkah 3 — Deploy Worker di Cloudflare (Gratis)
> **Catatan:** Worker ini tersusun modular menggunakan ES module ([`bot/worker.js`](worker.js) facade + `bot/src/*.js`), jadi gunakan **Actions → Deploy Telegram Bot** (di bawah) atau `wrangler deploy` alih-alih copy-paste satu file di editor browser agar seluruh modul ikut ter-bundle.

1. Login / daftar gratis di https://dash.cloudflare.com
2. Di menu kiri, buka **Compute (Workers) → Workers & Pages**, buat Worker (`tekocheng-lab` atau nama pilihanmu).
3. Isi **Secrets & Variables** di bawah, lalu jalankan **Actions → Deploy Telegram Bot** (disarankan) atau `npx wrangler deploy --keep-vars` di folder `bot/`.
4. Buka URL worker kamu (`https://kernel-builder-bot.<subdomain-kamu>.workers.dev`) di browser — harus muncul tulisan `kernel-builder telegram bot ok`.

### Langkah 4 — Isi Secrets & Variables di Cloudflare
1. Kembali ke halaman worker `kernel-builder-bot` → tab **Settings** → **Variables and Secrets** → klik **+ Add**.
2. Tambahkan **5 item** berikut:

| Nama | Type | Isi |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | **Secret** | Token bot dari `@BotFather` (boleh bot yang sama dengan notifikasi build) |
| `TELEGRAM_WEBHOOK_SECRET` | **Secret** | Password acak buatanmu sendiri, misal `kb_secret_98421xYz` (huruf/angka/`_`/`-` saja) |
| `ALLOWED_USER_IDS` | **Secret** | Telegram User ID dari Langkah 1 (bisa lebih dari satu, pisahkan koma) |
| `GH_TOKEN` | **Secret** | Token `github_pat_...` dari Langkah 2 |
| `GH_REPO` | **Text** | `tekocheng/kernel-builder` |
| `TELEGRAM_REPO` | **Text** *(opsional)* | `tekocheng/telegram-artifact` (default; menyimpan `news-feed.yml`, `config/news-feeds.json`, dan `telegram-news-state`) |
| `LICENSE_ED25519_PRIVATE_KEY` | **Secret** *(untuk KerneLab Pro)* | Kunci privat Ed25519 dalam format PKCS#8 DER base64 (48 byte) atau seed mentah 64 karakter hex |
| `KERNELAB_LICENSE_REPO` | **Text** *(opsional)* | `TELEGRAM_REPO` / `tekocheng/telegram-artifact` (repo default untuk fallback Draft Release `kernelab-pro-licenses` dengan aset `licenses.json` bila KV belum di-bind) |
| `PRO_CONTACT_LABEL` | **Text** *(opsional)* | Label kontak dukungan/pembelian pada `/api/license/config` (default: `617373686f6c65`) |
| `PRO_PURCHASE_URL` | **Text** *(opsional)* | Tautan pembelian/info publik pada `/api/license/config` (default: `https://github.com/tekocheng/kernelab-releases`) |
| `PRO_PRICE_HINT` | **Text** *(opsional)* | Keterangan harga opsional pada `/api/license/config` |

*(Opsional Binding KV)*: Pasang namespace Cloudflare KV bernama `KERNELAB_LICENSES` di Dashboard Cloudflare jika ingin memakai KV. Jika `KERNELAB_LICENSES` tidak di-bind, Worker otomatis memakai fallback GitHub Draft Release tersembunyi (`tag_name: kernelab-pro-licenses`, aset `licenses.json`) di `KERNELAB_LICENSE_REPO` memakai `GH_TOKEN`.

3. Klik **Deploy / Save** agar secret aktif.

### Langkah 5 — Sambungkan Bot Telegram ke Worker (`setWebhook`)
Jalankan 1 perintah ini di Termux (ganti 3 nilai di dalamnya sesuai milikmu):

```bash
curl -sS -X POST "https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/setWebhook" \
  -d "url=https://kernel-builder-bot.<subdomain>.workers.dev" \
  -d "secret_token=<TELEGRAM_WEBHOOK_SECRET>"
```

Jika berhasil, responsnya akan seperti ini:
```json
{"ok":true,"result":true,"description":"Webhook was set"}
```

*(Opsional)* Cek status webhook kapan saja:
```bash
curl -sS "https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/getWebhookInfo"
```

### Langkah 6 — Tes di Telegram!
Buka chat dengan bot kamu di Telegram, lalu ketik:
- `/build` → muncul menu tombol interaktif (**AOSPA**, **AOSPA LKM**, **AOSP**, **Melt**, **Bouquet**, **Quick Presets**, **Ops**, **Health**, **Workflow Status**, **Latest Releases**). Tinggal tap-tap opsi (Manager, SUSFS, NoMount, Droidspaces, LTO, Scope, Extra Kconfig, Tweaks, Draft) lalu tap **Start Build**.
- `/lkm [ksu|ksu-next|sukisu|bakasu|kowx|nomount-only|all] [branch=calcite|beryl|vauxite] [nomount=true|false] [ref=<sha|uname>] [draft]` → menjalankan `build-aospa-lkm.yml` untuk kompilasi `kernelsu.ko` dan/atau `nomount.ko` (+ repack ZIP metamodule NoMount siap flash).
- `/presets [id]` → profil build favorit 1-tap dari `config/presets.json` dengan layar konfirmasi sebelum dispatch.
- `/ops [id]` → kontrol maintenance workflow (`check-updates`, `auto-build`, `cleanup-dry`, `cleanup`, `state-backup`, `digest-admin`, `digest-channel`) dengan konfirmasi 2 langkah.
- `/health` → ringkasan status terakhir seluruh workflow terjadwal, sisa kuota GitHub API core, dan sisa masa aktif `GH_TOKEN`.
- `/stats [rom]` → analitik build dari run & rilis terbaru (success rate, rata-rata/min/maks durasi build, selisih ukuran Image, dan tren ccache hit rate).
- `/check` → menampilkan perintah cek kesehatan kernel di Termux (`kb-check.sh` yang otomatis terpasang lewat AnyKernel3, mendukung `--brief` untuk `/verify` dan `--doctor` auto-fix).
- `/verify <tag> [catatan | --clear]` → menandai rilis draft/publik sebagai **Tested on device** (mendukung paste langsung output `kb-check.sh --brief` maupun link GitHub/Hub, tetap membersihkan emoji), menampilkan badge **Verified** di Web Kernel Hub dan baris `Status: Tested on device (...)` saat `/promote` ke channel publik.
- `/drafts` → daftar build draft & pre-release yang tertunda dengan tombol 1-tap **Promote**, **Verify**, dan konfirmasi **Delete** (khusus draft).
- `/changelog [rom]` → cek commit upstream terbaru sejak rilis terakhir via GitHub Compare API, menampilkan tingkat risiko (`HIGH` / `MEDIUM` / `LOW`), plus tombol 1-tap **Build Now** & **Pre-Flight Guard**.
- `/logs [run_id]` → cek job yang gagal, step yang gagal, dan pesan error langsung di chat (otomatis ambil run gagal terakhir jika `run_id` kosong).
- `/latest [rom]` → tampilkan release terbaru per ROM (atau filter ROM tertentu) lengkap dengan link download ZIP & SHA-256.
- `/releases [rom]` → tampilkan 5 release terbaru (semua ROM atau per ROM) lengkap dengan tombol 1-tap **Rebuild** lewat `reproduce.yml` serta tombol **Diff Latest 2**.
- `/diff [rom | tag1 tag2]` → bandingkan 2 release terbaru (per ROM atau semua ROM) maupun dua tag rilis tertentu (perubahan commit kernel, selisih ukuran Image, perubahan `.config`, dan peringatan regresi).
- `/status` → lihat 6 run terbaru + tombol **Cancel** untuk build aktif dan tombol **Logs** untuk build yang gagal.
- `/rebuild <tag|run_id> [susfs=stable] [manager=ksu] [kconfig=...] [dry]` → jalankan `reproduce.yml` untuk build ulang rilis/run lama.
- `/dryrun [rom|all] [ksu|ksu-next|sukisu|bakasu|none] [susfs=...] [kconfig=...]` → jalankan `dry-run.yml` uji cepat patch & config.
- `/testsusfs [rom] [manager] [susfs=latest|stable] [susfs_ref=<sha>] [ksu_ref=<sha>]` → jalankan `test-susfs.yml` sandbox uji cepat (~60 detik) patch SUSFS tanpa compile penuh.
- `/matrix [both|latest|stable]` → jalankan `compat-matrix.yml` matriks kompatibilitas ROM x Manager x SUSFS (~2 menit).
- `/compat <uname>` → cocokkan output `uname -r` dari HP dengan release kernel & AOSPA LKM yang kompatibel, plus tombol 1-tap build AOSPA LKM jika vermagic belum tersedia.
- `/promote <tag> [dry] [nopublic] [force]` → jalankan `promote-release.yml` untuk mempromosikan release draft/beta yang sudah dites menjadi stable dan upload ZIP terverifikasi ke channel publik tanpa rebuild (otomatis melewati release yang sudah stable kecuali diberi `force`). Saat `draft_release=true` (atau Repo Variable opsional `TELEGRAM_PROMOTE_ONLY=true`), ZIP awal dikirim khusus ke DM Admin lengkap dengan tombol otomatis **Promote to Public** (konfirmasi 1-tap).
- `/promoteapp [tag|latest] [dry] [catatan]` (alias `/kernelab`) → jalankan `promote-kernelab.yml` di `tekocheng/telegram-artifact` untuk memverifikasi `SHA256SUMS.txt` dan meng-upload APK signed KerneLab dari `tekocheng/kernelab-releases` langsung ke channel publik (`TELEGRAM_CHAT_ID`). Juga otomatis dipicu lewat tombol 2-tap **Promote to Public** pada notifikasi DM Admin KerneLab (`klpromote:*`).
- `/yank <tag> [alasan] [--announce] [dry]` → konfirmasi 2 langkah tarik darurat release publik bermasalah kembali ke draft (`[YANKED]`), menghapus slot di indeks ter-pin, serta opsional kirim peringatan penarikan ke channel (lihat [`docs/operations/README.id.md`](../docs/operations/README.id.md)).
- `/news [check | dry [feed] | seed [feed] | force <feed> | mute <feed> | unmute <feed> | directory | repin | <feed>]` → cek status feed berita terkurasi (`config/news-feeds.json`, state `telegram-news-state`), mute/unmute feed, perbarui/pin ulang **Latest APK & Tools Directory**, dan jalankan `news-feed.yml` (lihat [`docs/news-feed/README.id.md`](../docs/news-feed/README.id.md)).
- `/announce <channel|news> [--silent] <message>` → preview dan konfirmasi 2 langkah untuk kirim pengumuman rapi tanpa emoji (link GitHub dan Hub diizinkan) ke channel build (`TELEGRAM_CHAT_ID`) atau channel berita (`TELEGRAM_NEWS_CHAT_ID`, fallback ke `TELEGRAM_CHAT_ID`).
- `/id` → tampilkan Telegram User ID kamu (tinggal tempel ke `TELEGRAM_ADMIN_CHAT_ID` agar dapat DM pribadi saat build selesai/gagal).
- `/genkey [catatan] [max_devices=2]` → buat license key KerneLab Pro baru (`KLAB-XXXX-XXXX-XXXX-XXXX`) dan simpan ke store.
- `/signkey <device_hash_64hex> [catatan]` → buat key yang langsung terikat ke `<device_hash>` sekaligus mengembalikan token offline Ed25519 `KLAB1.<payload>.<sig>`.
- `/keyinfo <key>` → tampilkan status (`ACTIVE`/`REVOKED`/`EXPIRED`), catatan, jumlah & prefix perangkat terikat, tanggal dibuat, serta alasan pencabutan.
- `/resetkey <key>` → hapus daftar perangkat terikat agar pembeli bisa memindahkan lisensi ke HP baru.
- `/revokekey <key> [alasan]` → cabut license key beserta timestamp dan alasannya.
- `/listkeys` → ringkasan total/aktif/terikat/dicabut dan 15 key terbaru.
- `/aospa ksu susfs=stable nomount=stable droidspaces lto=full kconfig=ntsync,mglru [tweaks]` → langsung jalan tanpa menu.
- `/aosp evolutionx ksu-next susfs=stable scope=image-only` → langsung build AOSP.
- `/melt susfs=stable kconfig=ntsync` atau `/bouquet` → langsung build Pzqqt.

---

## HTTP API Lisensi KerneLab Pro
Endpoint publik yang dilayani Worker yang sama (tanpa header webhook secret Telegram):
- `GET /api/license/config`: mengembalikan `{ ok, contact_label, purchase_url, price_hint, max_devices_default }`.
- `POST /api/license/activate`: memvalidasi `{ license_key, device_hash, app_version }`, mengecek status pencabutan/kedaluwarsa serta kuota perangkat (idempoten untuk `device_hash` yang sama), mengikat perangkat baru, lalu mengembalikan `{ ok, token, tier, key_masked, bound_devices, max_devices, issued_at, expires_at }` bertanda tangan Ed25519 (`KLAB1.<b64url(payload)>.<b64url(sig)>`).
- `POST /api/license/verify`: memvalidasi `{ license_key, device_hash }` (atau `{ token, device_hash }` dengan token offline `KLAB1...` untuk verifikasi latar belakang) dan mengembalikan `{ ok, active, revoked, bound, bound_devices, max_devices, reason }`.

---

## Arsitektur Modular (`bot/src/`)
- [`bot/worker.js`](worker.js): facade entrypoint, katalog build (`DEVICES`, `AOSP_SOURCES`, `MANAGERS`, `LKM_VARIANTS`, `BUILD_PRESETS`), parser command cepat, state menu interaktif, dependency injection berbasis pure factory (`createReleasesDiff`, `createOpsHealth`, `createChangelog`, `createCron`, `createLicenseManager`, `createHandlers` tanpa mutable singleton), serta export handler `fetch` & `scheduled`.
- `bot/src/core.js`: validasi webhook secret, allowlist user, penyensoran secret, utilitas format HTML, client `ghFetch` / `tgApi`, dan dispatch workflow.
- `bot/src/license.js`: penandatanganan token offline Ed25519 KerneLab Pro, endpoint HTTP `/api/license/*`, penyimpanan KV + fallback GitHub Draft Release (`kernelab-pro-licenses` / `licenses.json`), rate-limiting ringan, serta command admin `/genkey`..`/listkeys` (`createLicenseManager` factory).
- `bot/src/ops_health.js`: `/ops`, `/health` (termasuk hitung mundur kedaluwarsa `GH_TOKEN`), `/logs`, `/stats`, `/queue`, `/rollback`, `/status`, dan `/check` (`createOpsHealth` factory).
- `bot/src/releases_diff.js`: `/latest`, `/releases`, `/diff`, `/compat`, `/verify`, dan `/drafts` (`createReleasesDiff` factory).
- `bot/src/channel_news.js`: `/channel`, `/news`, `/announce`, `/yank`, `/editcaption`, `/pinindex`, `/promote`, dan `/promoteapp`.
- `bot/src/changelog.js`: inspeksi commit upstream `/changelog` dan deteksi risiko hook kernel (`createChangelog` factory).
- `bot/src/handlers.js`, `bot/src/handlers_commands.js`, `bot/src/handlers_callbacks_ops.js`, `bot/src/handlers_callbacks_build.js`: komposer tipis beserta router terpisah untuk slash command, callback ops/channel/news, dan callback build/release/diff/draft.
- `bot/src/cron.js`: runner cron schedule news feed + alert token (`createCron` factory).

## Auto-Deploy via GitHub Actions (Tanpa Copy-Paste di Browser HP)
Daripada edit manual di Chrome HP, workflow `.github/workflows/deploy-bot.yml` otomatis mengecek syntax/unit test lalu meng-update Worker bundle (`bot/worker.js` + `bot/src/*.js`) di Cloudflare setiap kali folder `bot/` berubah di `main` (atau bisa dijalankan manual lewat **Actions → Deploy Telegram Bot**). Semua Secrets & Variables lama di Cloudflare tetap aman karena memakai `--keep-vars`.

1. **Buat Cloudflare API Token**:
   - Buka https://dash.cloudflare.com/profile/api-tokens → **Create Token**.
   - Pilih template **Edit Cloudflare Workers** (`Account → Workers Scripts: Edit`).
   - Pada **Account Resources**, pilih akun Cloudflare kamu → **Continue to summary → Create Token**, lalu salin tokennya.
2. **Salin Cloudflare Account ID**:
   - Buka halaman **Workers & Pages** di Cloudflare Dashboard — kode 32 karakter hex pada URL (`dash.cloudflare.com/<ACCOUNT_ID>/workers-and-pages`) atau sidebar kanan adalah `CLOUDFLARE_ACCOUNT_ID`.
3. **Tambahkan Secret di GitHub** (**Settings → Secrets and variables → Actions → Secrets**):
   - `CLOUDFLARE_API_TOKEN` = token dari langkah 1.
   - `CLOUDFLARE_ACCOUNT_ID` = Account ID 32 karakter dari langkah 2 *(boleh juga disimpan sebagai Variable)*.
   - *(Opsional Variable)* `CLOUDFLARE_WORKER_NAME` = nama Worker di Cloudflare jika berbeda dari `name` di `bot/wrangler.toml`.
4. **Jalankan sekali** lewat **Actions → Deploy Telegram Bot → Run workflow** (atau saat `bot/worker.js` di-push).
5. **Cron Otomatis News Feed**: Saat deploy memakai `wrangler`, Cron Trigger Cloudflare `17 */2 * * *` di `bot/wrangler.toml` (`[triggers]`) ikut aktif otomatis agar `news-feed.yml` jalan rutin tiap 2 jam tanpa macet antrean menit `:00` GitHub. Pasang `NEWS_CRON_ENABLED=false` di Cloudflare Worker Variables untuk menjeda cron Worker saja, atau `NEWS_FEED_ENABLED=false` di GitHub Repository Variables untuk menjeda jadwal Cloudflare dan GitHub sekaligus (lihat [`docs/news-feed/README.id.md`](../docs/news-feed/README.id.md)).

---

## Opsi Deploy via CLI (`wrangler`)
Jika ingin deploy lewat terminal:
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
- **Bot tidak membalas sama sekali**:
  - Cek `ALLOWED_USER_IDS` di Cloudflare apakah sudah sama persis dengan User ID kamu.
  - Jalankan `getWebhookInfo` — pastikan `url` sesuai dan `last_error_message` kosong.
- **Error `HTTP 403` saat klik Start Build, `/latest`, `/drafts`, atau `/verify`**:
  - Pastikan `GH_TOKEN` punya izin **Actions: Read and write** (ditambah **Contents: Read-only** untuk repo private, atau **Contents: Read and write** jika memakai list/hapus `/drafts` dan `/verify`) pada `GH_REPO`.
- **Error `HTTP 422`**:
  - Pastikan branch `GH_REF` (default `main`) sudah memiliki workflow terbaru (`build-aospa.yml`, `build-aosp.yml`, `build-pzqqt.yml`, `reproduce.yml`, `dry-run.yml`).
