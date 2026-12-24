# Panduan Telegram News Feed

> **Bahasa:** [English](README.md) · **Bahasa Indonesia**

**Telegram News Feed** (`.github/workflows/news-feed.yml`, dijalankan oleh `scripts/news_feed.py` dan dikonfigurasi lewat `config/news-feeds.json` di `tekocheng/telegram-artifact`) memantau otomatis rilis root manager, toolchain, commit SUSFS, commit kernel AOSPA, CI upstream, rilis kernel Linux, berita kernel Linux, Android Security Bulletin, dan berita OOT terkurasi, lalu memposting update HTML minimalis yang bersih ke Telegram.

---

## Arsitektur Inti & Aturan Keamanan

- **Tanpa emoji & link publik diizinkan**: Semua pesan publik otomatis menghapus emoji sambil tetap menjaga link rilis/commit/download upstream serta tombol link `Releases`, `OTA`, dan `Hub` (`Run Logs` dan alert ops CI tetap privat khusus `TELEGRAM_ADMIN_CHAT_ID`).
- **Anti-backfill & seed awal otomatis (`telegram-news-state`)**: Status item yang sudah dilihat disimpan pada draft GitHub Release tersembunyi bertag `telegram-news-state`. Feed baru otomatis di-seed diam-diam pada poll pertama agar rilis/commit lama tidak membanjiri channel, dan batas scan berhenti begitu menyentuh ID yang sudah tercatat.
- **Pengelompokan commit burst (`group_commits: true`)**: Saat banyak commit upstream masuk sekaligus dalam satu jendela poll (misalnya rebase atau push multi-patch), tipe `github_commits` otomatis menggabungkannya menjadi 1 pesan ringkas (maksimal `max_commits_per_post`, default `8`) lengkap dengan link `/compare/...` GitHub agar channel tidak penuh spam.
- **Aman saat kirim Telegram gagal**: Jika pengiriman ke Telegram gagal, `seen_ids` tidak dimajukan sehingga item atau grup commit yang gagal terkirim otomatis dicoba ulang pada poll berikutnya.
- **Aman untuk forum & release index**: Fitur **Latest APK & Tools Directory** hanya mengedit 1 pesan ter-pin secara in-place dan hanya memanggil `pinChatMessage` saat pesan baru dibuat ulang. Sistem **tidak pernah** memanggil `unpinAllChatMessages`, sehingga pin **Latest Releases Index** di channel yang sama tetap aman.

---

## Penjadwalan Ganda (Cloudflare Worker Cron + Cadangan GitHub Actions)

Scheduler bawaan GitHub Actions (`on.schedule`) berjalan di antrean *best-effort* sehingga sering tertunda atau terlewat di jam puncak UTC (`00:00 UTC`, `02:00 UTC`, dst). Untuk mengatasinya, news feed memakai 2 lapis pemicu:

| Lapisan | Lokasi Konfigurasi | Jadwal (UTC) | Peran | Anti-Dobel & Kontrol Jeda |
| --- | --- | --- | --- | --- |
| **Utama** | `bot/wrangler.toml` (`[triggers]`) + `bot/worker.js` (`scheduled`) | `17 */2 * * *` (tiap 2 jam di menit `:17`, jam genap UTC) | Cloudflare Worker memicu `workflow_dispatch` ke `news-feed.yml` dengan `scheduled_trigger=true` | Otomatis skip jika ada run `news-feed.yml` aktif atau baru sukses < 15 menit lalu; tunduk pada `NEWS_FEED_ENABLED=false` (GitHub Var) dan `NEWS_CRON_ENABLED=false` (Worker Var) |
| **Cadangan** | `.github/workflows/news-feed.yml` (`on.schedule`) | `47 */4 * * *` (di luar jam puncak, tiap 4 jam di menit `:47`) | Cadangan bawaan GitHub Actions bila Worker Cron belum di-deploy | Tunduk pada `NEWS_FEED_ENABLED=false` (GitHub Var) |

### Cara Pause News Otomatis Tanpa Mematikan `/news` Manual
- Tambahkan GitHub Repository Variable `NEWS_FEED_ENABLED` = `false` di **Settings -> Secrets and variables -> Actions -> Variables**. Baik Cloudflare Worker Cron (`scheduled_trigger=true`) maupun `schedule` GitHub Actions akan langsung skip, sedangkan `/news` manual lewat bot atau UI Actions tetap berjalan.
- Alternatif lain, pasang `NEWS_CRON_ENABLED` = `false` di Cloudflare Worker (**Variables and Secrets**) jika ingin mematikan cron Worker saja tanpa mengganggu perintah slash bot.

---

## Secrets & Repository Variables

### Pengaturan di GitHub Repository (`Settings -> Secrets and variables -> Actions`)
| Nama | Jenis | Wajib | Perilaku |
| --- | --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Secret | Ya | Token bot untuk kirim berita, update Tools Directory, dan `/announce`. |
| `TELEGRAM_CHAT_ID` | Secret | Ya *(kecuali `TELEGRAM_NEWS_CHAT_ID` diisi)* | Channel/grup publik default (bisa dipisah koma, mendukung `:<topic_id>`). |
| `TELEGRAM_TOPIC_ID` | Secret / Variable | Tidak | Forum `message_thread_id` default untuk `TELEGRAM_CHAT_ID`. |
| `TELEGRAM_NEWS_CHAT_ID` | Secret / Variable | Tidak | Channel/grup khusus berita. Jika kosong, otomatis memakai `TELEGRAM_CHAT_ID`. |
| `TELEGRAM_NEWS_TOPIC_ID` | Secret / Variable | Tidak | Topik forum khusus **hanya** saat `TELEGRAM_NEWS_CHAT_ID` diisi (tidak mencampur `TELEGRAM_TOPIC_ID` antar-channel). |
| `NEWS_FEED_ENABLED` | Variable | Tidak | Set ke `false` untuk menjeda poll terjadwal sementara pemicu manual `/news` tetap aktif. |

### Mode Satu Channel (`TELEGRAM_NEWS_CHAT_ID` tidak diisi)
Bila rilis build kernel dan feed berita masuk ke `TELEGRAM_CHAT_ID` yang sama:
- Tidak pernah memanggil `unpinAllChatMessages`, jadi pin `Latest Releases Index` tidak tersentuh.
- `Latest APK & Tools Directory` cukup memakai 1 pesan ter-pin yang diedit in-place saat ada versi tool baru.
- `respect_quiet_hours: true` (senyap `23:00–07:00 UTC+7`) dan `group_commits: true` menjaga channel tetap rapi tanpa spam notifikasi malam.

### Binding Cloudflare Worker
Worker Cron memakai `GH_TOKEN` (`Actions: Read and write`), `GH_REPO` (default `tekocheng/kernel-builder`), serta variabel opsional `GH_REF` (`main`) yang sudah dipakai bot Telegram (lihat `bot/README.id.md`), ditambah opsional `NEWS_CRON_ENABLED=false`.

---

## Daftar 28 Feed Aktif (`config/news-feeds.json`)

| ID | Tipe | Source / Branch | Directory | Quiet Hours | Keterangan |
| --- | --- | --- | --- | --- | --- |
| `llvm` | `github_release` | `llvm/llvm-project` | Ya | Tidak | Mengabaikan tag `-rc`/`-init`/`alpha`/`beta`, menyertakan link mirror Slim LLVM. |
| `kernelsu` | `github_release` | `tiann/KernelSU` | Ya | Tidak | Menampilkan link `.apk` + ukuran file. |
| `kernelsu-next` | `github_release` | `KernelSU-Next/KernelSU-Next` | Ya | Tidak | Menampilkan link `.apk` + ukuran file. |
| `sukisu-nova` | `github_release` | `SukiSU-Nova/SukiSU-Nova` | Ya | Tidak | Filter APK universal/arm64-v8a. |
| `bakasu` | `github_release` | `Baka-SU/BakaSU` | Ya | Tidak | Menyertakan pre-release (`include_prerelease: true`). |
| `nomount` | `github_release` | `maxsteeel/nomount` | Ya | Tidak | Pelacak rilis NoMount resmi. |
| `droidspaces` | `github_release` | `ravindu644/Droidspaces-OSS` | Ya | Tidak | Menampilkan link APK universal. |
| `rezygisk` | `github_release` | `PerformanC/ReZygisk` | Ya | Tidak | Pelacak aset modul ReZygisk. |
| `playintegrityfork` | `github_release` | `osm0sis/PlayIntegrityFork` | Ya | Tidak | Pelacak rilis PlayIntegrityFork. |
| `magisk` | `github_release` | `topjohnwu/Magisk` | Ya | Tidak | Mencocokkan file `^Magisk-v.*\.apk$`. |
| `apatch` | `github_release` | `bmax121/APatch` | Ya | Tidak | Menampilkan link APK rilis. |
| `susfs-510` | `gitlab_commits` | `simonpunk/susfs4ksu` (`gki-android12-5.10`) | Tidak | Tidak | Pelacak commit SUSFS 5.10. |
| `susfs-66` | `gitlab_commits` | `simonpunk/susfs4ksu` (`gki-android15-6.6`) | Tidak | Tidak | Pelacak commit SUSFS 6.6 (`admin_build_actions`). |
| `aospa-kernel` | `github_commits` | `aospa-shadedark/android_kernel_xiaomi_sm8450` (`calcite`) | Tidak | Ya | Menggabungkan burst commit jadi 1 ringkasan + tombol 1-tap Admin. |
| `aospa-modules` | `github_commits` | `aospa-shadedark/android_kernel_xiaomi_sm8450-modules` (`calcite`) | Tidak | Ya | Pelacak commit modul AOSPA sm8450 (`calcite`). |
| `evox-66` | `github_commits` | `Evolution-X-Devices/kernel_xiaomi_sm8450` (`cnb-6.6`) | Tidak | Ya | Pelacak commit kernel Evolution X 6.6 (`cnb-6.6`). |
| `pixelos-66` | `github_commits` | `tgiraud2007/android_kernel_xiaomi_sm8450-6.6` (`seventeen`) | Tidak | Ya | Pelacak commit kernel PixelOS 6.6 (`seventeen`). |
| `bianca-66` | `github_commits` | `nekoshirro/platform_kernel_xiaomi_marble` (`17-6.6`) | Tidak | Ya | Pelacak commit kernel Bianca Project AOSPA 6.6 (`17-6.6`). |
| `pzqqt-marble-ci` | `github_actions` | `Pzqqt/android_kernel_xiaomi_marble` (`.github/workflows/build.yml`) | Tidak | Ya | Pelacak build CI sukses beserta durasi & nama artefak. |
| `phoronix-linux` | `rss` | `https://www.phoronix.com/rss.php` | Tidak | Ya | Berita Linux/kernel tersaring kata kunci beserta preview aman. |
| `kernel-org` | `rss` | `https://www.kernel.org/feeds/kdist.xml` | Tidak | Ya | Rilis kernel mainline/stable/5.10/6.6/6.12 per cabang. |
| `android-security` | `asb` | `https://source.android.com/docs/security/bulletin/asb-overview` | Tidak | Ya | Pelacak buletin keamanan bulanan Android (ASB). |
| `zygisk-next` | `github_release` | `Dr-TSNG/ZygiskNext` | Ya | Tidak | Pelacak rilis Zygisk Next beserta aset modulnya. |
| `brene` | `github_release` | `rrr333nnn333/BRENE` | Ya | Tidak | Pelacak rilis modul/helper BRENE. |
| `morphe-manager` | `github_release` | `morpheapp/morphe-manager` | Ya | Tidak | Hanya rilis stable (`include_prerelease: false`); sorot file `.apk`. |
| `morphe-patches` | `github_release` | `morpheapp/morphe-patches` | Ya | Tidak | Hanya rilis patch stable (`include_prerelease: false`). |
| `microg-re` | `github_release` | `morpheapp/MicroG-RE` | Ya | Tidak | Hanya rilis stable (`include_prerelease: false`); sorot `icon-arm64-v8a.apk`. |
| `awesome-android-root` | `github_release` | `awesome-android-root/awesome-android-root` | Tidak | Tidak | Mengekstrak highlight rilis (`include_highlights: true`) dan tautan `awesome-android-root.xyz`. |
| `fc-barcelona` | `rss` | `https://feeds.bbci.co.uk/sport/football/teams/barcelona/rss.xml` | Tidak | Ya | Berita bola OOT FC Barcelona dari BBC Sport (`#FCBarcelona #OOT`, `link_preview_only: true` agar tampil sebagai link preview kecil minimalis tanpa `sendPhoto` besar). |

---

## Skema Konfigurasi (`config/news-feeds.json`)

### Bagian `defaults`
- `max_posts_per_run` *(bilangan bulat positif, default `2`)*: Maksimal post per feed dalam sekali jalan (batas global seluruh feed = `8` post per eksekusi).
- `auto_directory` *(bool, default `true`)*: Otomatis menyinkronkan pesan ter-pin Tools Directory tiap ada tool berflag `directory: true` yang naik versi.
- `directory_title` *(string non-kosong)*: Judul header direktori (`Latest APK & Tools Directory`).
- `directory_topic_id` *(string angka atau `""`)*: Topic forum khusus untuk pesan direktori ter-pin.
- `quiet_hours` *(object)*:
  - `enabled` *(bool)*
  - `tz_offset_hours` *(int `-12..14`, default `7` untuk WIB / UTC+7)*
  - `start_hour`, `end_hour` *(int `0..23`, mis. `23` s/d `7`)* — feed berflag `respect_quiet_hours: true` otomatis memakai `disable_notification: true` di jam ini.

### Field Tiap Feed & Tipe Adapter
Field wajib tiap item `feeds`:
- `id`: slug huruf kecil sesuai pola `^[a-z0-9][a-z0-9-]{0,31}$` (dibatasi <= 32 karakter agar `callback_data` tombol inline Telegram selalu di bawah batas 64 byte).
- `type`: salah satu dari `github_release`, `github_commits`, `gitlab_commits`, `github_actions`, `rss`, `asb`.
- `title`: judul tampilan.
- `enabled`: boolean (`true` / `false`).

Field opsional umum: `hashtags`, `directory` *(khusus release)*, `respect_quiet_hours`, `topic_id`, `max_posts_per_run`, `admin_build_actions` (daftar tombol 1-tap DM Admin: `build-aospa`, `build-aospa-lkm`, `build-evox`, `preflight-aospa`, `preflight-evox`, `preflight-pixelos`, `preflight-bianca`, `check-updates`).

Field khusus adapter:
- **`github_release`**: `repo` (`owner/repo`), `include_prerelease`, `highlight_apk`, `apk_regex`, `assets_inline_max`, `include_highlights` (`bool`), `highlights_max_lines` (`int > 0`), `tag_include_regex`, `tag_exclude_regex`, `tag_display_strip_prefix`, `tag_display_prefix`, `extra_links` (`[{label, text, url}]`).
- **`github_commits`**: `repo` (`owner/repo`), `branch` *(string wajib)*, `group_commits` (`bool`, default `true`), `max_commits_per_post` (`1..15`, default `8`).
- **`gitlab_commits`**: `repo` (path GitLab, mis. `simonpunk/susfs4ksu`), `branch`.
- **`github_actions`**: `repo` (`owner/repo`), `conclusions`, `workflows`, `branches`, `branch_hashtags`.
- **`rss`**: `url`, `format_style` (`""` / `"kernel_org"`), `subtitle`, `include_keywords`, `exclude_keywords`.
- **`asb`**: `url`.

#### Contoh Menambah Feed Commit GitHub Baru (Misalnya `aospa-modules`)
Cukup tambahkan satu blok JSON di dalam array `feeds` pada `config/news-feeds.json`:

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

Feed baru otomatis melakukan seed pada poll pertamanya tanpa membanjiri channel dengan commit lama, atau kamu bisa langsung jalankan `/news seed aospa-modules` setelah push.

---

## Kontrol via Bot Telegram & GitHub CLI

### Perintah Bot Telegram (khusus Admin `ALLOWED_USER_IDS`)
- `/news` — ringkasan status 28 feed, feed yang di-mute, status pin Tools Directory, deteksi izin draft, beserta tombol inline.
- `/news <feed>` — detail 1 feed lengkap dengan tombol **Check Feed**, **Dry Run**, **Force Post Latest**, **Mute/Unmute**, dan **Seed Feed**.
- `/news check [feed]` — jalankan poll langsung untuk semua feed aktif (atau 1 feed).
- `/news dry [feed]` — mode preview di GitHub Actions Step Summary tanpa kirim pesan Telegram dan tanpa mengubah state.
- `/news seed [feed]` — simpan kondisi terbaru upstream ke state tanpa memposting backlog.
- `/news force <feed>` — paksa kirim item terbaru `<feed>` walau sudah pernah tercatat.
- `/news mute <feed>` / `/news unmute <feed>` — matikan sementara / aktifkan kembali 1 feed tanpa edit file git.
- `/news directory` / `/news repin [dry]` — perbarui atau buat ulang + pin ulang pesan **Latest APK & Tools Directory**.
- `/announce <channel|news> [--silent] <pesan>` — preview konfirmasi 2 langkah untuk kirim pengumuman rapi tanpa emoji ke channel build (`TELEGRAM_CHAT_ID`) atau channel berita (`TELEGRAM_NEWS_CHAT_ID`, fallback ke `TELEGRAM_CHAT_ID`).

### Contoh GitHub CLI
```bash
# Preview dry-run 1 feed
gh workflow run news-feed.yml -R tekocheng/kernel-builder \
  -f action=poll -f feed_id=aospa-kernel -f dry_run=true

# Seed feed baru tanpa kirim riwayat lama
gh workflow run news-feed.yml -R tekocheng/kernel-builder \
  -f action=poll -f feed_id=aospa-kernel -f seed_only=true

# Mute / unmute feed
gh workflow run news-feed.yml -R tekocheng/kernel-builder \
  -f action=mute -f feed_id=phoronix-linux
```

---

## Validasi & Troubleshooting

- Validasi skema otomatis berjalan di CI (`Validate Builder` -> `scripts/validate.py` -> `validate_news_feeds`), dengan unit test di `tests/test_news_feed.py` serta `tests/test_telegram_bot_worker.py`.

Masalah umum:
- **Alert error beruntun & Tab Tools Hub**: Bila suatu feed gagal 3 kali berturut-turut, bot mengirim 1x DM alert ke Admin hingga pulih. **Web Kernel Hub** juga memiliki tab **Tools & APKs** untuk download tool/APK langsung dari `config/news-feeds.json`. Lihat [`docs/operations/README.id.md`](../operations/README.id.md) untuk Token Watchdog, State Backup/Restore, dan `/yank`.
- **Log menampilkan `Telegram News Feed skipped`**: Secret `TELEGRAM_BOT_TOKEN` atau `TELEGRAM_CHAT_ID` / `TELEGRAM_NEWS_CHAT_ID` belum terisi.
- **Menu `/news` menampilkan `draft state hidden` / `unseeded`**: `GH_TOKEN` Worker belum diberi izin `Contents: Read and write`, sehingga draft `telegram-news-state` disembunyikan oleh GitHub. Tambah izin **Contents: Read and write** pada token lalu tekan Refresh.
- **Belum ada run otomatis di tab Actions**: Pastikan `Deploy Telegram Bot` (`deploy-bot.yml`) sudah sukses dengan `CLOUDFLARE_API_TOKEN` & `CLOUDFLARE_ACCOUNT_ID` agar Cron Trigger Cloudflare `17 */2 * * *` ikut ter-deploy, lalu pastikan `NEWS_FEED_ENABLED` (GitHub Var) dan `NEWS_CRON_ENABLED` (Cloudflare Var) tidak bernilai `false`.
- **Satu feed berhenti posting**: Jalankan `/news <feed>` di bot untuk mengecek apakah feed berstatus `muted`, `disabled`, atau memiliki `last_error`.
- **Pesan Tools Directory terhapus di Telegram**: Jalankan `/news repin` untuk membuat dan mem-pin ulang direktori tanpa mengganggu pin `Latest Releases Index`.
