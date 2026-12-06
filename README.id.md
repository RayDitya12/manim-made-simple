![Manim Made Simple: tanda aplikasi Mms, nama proyek, dan tagline "Animated text videos, no coding needed."](docs/banner.png)

# Manim Made Simple

Buat video teks beranimasi bergaya Manim, tanpa perlu bisa ngoding.

Aplikasi desktop sumber terbuka (Electron + FastAPI + Manim Community Edition)
untuk pengguna non-teknis: isi formulir, tekan Generate, tonton videonya, ubah
pengaturannya, lalu unduh. Semuanya berjalan luring di komputer Anda. Antarmuka
tersedia dalam bahasa Inggris dan Indonesia, dan mengikuti bahasa sistem Anda.

Proyek ini independen. Tidak berafiliasi dengan dan tidak didukung oleh
Manim Community, Grant Sanderson, atau 3Blue1Brown.

https://github.com/user-attachments/assets/c2f76fbb-ea78-47cc-93d5-cc979a6e8b6b

## Unduh dan pasang

Semua installer untuk setiap rilis ada di
[halaman release](https://github.com/RayDitya12/manim-made-simple/releases/latest).
Aplikasi ini membawa Python, FFmpeg, dan font-nya sendiri, jadi komputer tempatnya
dipasang tidak perlu punya apa pun, dan setelah dipasang tidak ada data yang keluar
dari komputer Anda. Berkasnya besar (sekitar 300 sampai 380 MB) karena runtime yang
ikut dibundel; ukuran itu trade-off sadar demi aplikasi yang sepenuhnya luring.

### Windows 10/11 x64 (resmi)

1. Unduh `manim-made-simple-<versi>-win-x64.exe` dari rilis terbaru.
2. Jalankan. Pemasangannya per-pengguna (`%LOCALAPPDATA%\Programs\Manim Made Simple`)
   dan tidak butuh hak administrator.
3. Buka **Manim Made Simple** dari Start menu. Layar pertama adalah pemeriksaan
   mandiri yang menyebut versi Python, Manim, dan FFmpeg yang benar-benar dipakai
   aplikasi.

Installer ini tidak ditandatangani secara kode (tidak code-signed), jadi Windows
SmartScreen menampilkan peringatan saat pertama kali dijalankan ("More info" →
"Run anyway") dan sebagian antivirus menandai installer NSIS yang tidak bertanda.
Lihat [Masalah yang diketahui](#masalah-yang-diketahui).

### Linux x64 (resmi)

1. Unduh `manim-made-simple-<versi>-linux-x86_64.AppImage`.
2. Buat file-nya bisa dieksekusi lalu jalankan:

   ```bash
   chmod +x manim-made-simple-<versi>-linux-x86_64.AppImage
   ./manim-made-simple-<versi>-linux-x86_64.AppImage
   ```

AppImage membutuhkan pustaka GTK, Cairo, dan Pango yang sudah disediakan distribusi
Anda untuk aplikasi desktop mana pun; sistem headless tanpa pustaka itu bukan target
yang didukung. Di sistem tanpa pustaka FUSE2, jalankan file yang sama dengan
`--appimage-extract-and-run` tanpa perlu me-mount.

### macOS (eksperimental)

Build macOS tidak ditandatangani, belum diuji siapa pun di Mac sungguhan, dan
ditandai boleh-gagal (allowed-to-fail) di CI. Anggap build ini eksperimental, bukan
janji bahwa jendelanya akan terbuka. Tersedia berkas `.dmg` untuk Apple silicon
(`-mac-arm64`) dan Intel (`-mac-x64`).

Setelah menyalin aplikasinya ke Applications, macOS akan menolak peluncuran pertama:

1. Coba buka satu kali; macOS akan melaporkan aplikasi ini dari pengembang yang tidak
   dikenal.
2. Buka **System Settings** → **Privacy & Security**, lalu gulir ke pesan tentang
   Manim Made Simple.
3. Tekan **Open Anyway**, lalu konfirmasi. Setelah itu aplikasi bisa dibuka seperti
   biasa.

## Cara memakai aplikasinya

Ketik teks Anda, pilih satu dari 23 animasi teks, font, ukuran, warna, dan latar
(solid, transparan, atau gradasi dua warna), lalu tentukan ukuran keluaran:
dropdown **Resolusi** dan
**Laju bingkai** membentang dari 360p sampai 2160p (4K) dan 15 sampai 120 fps.
Tekan **Buat** dan klip diputar di jendela persis dengan pengaturan itu; ubah
apa pun dan render ulang, atau tekan **Unduh** untuk menyimpan berkas yang
sama. Dropdown **Preset** mengisi formulir dengan gaya siap pakai (intro judul,
lower third, subtitle). Tujuh font sudah ikut terpasang, dan dropdown font juga
mendaftarkan semua font yang terpasang di komputer Anda, dikelompokkan supaya
keduanya mudah dibedakan. Pengaturan terakhir Anda diingat antar jalankan, dan
antarmuka mengikuti bahasa sistem, dengan pengalih Inggris/Indonesia dan
terang/gelap di kepala halaman.

Setiap hasil render disimpan di cache disk, jadi menekan Generate lagi dengan
pengaturan yang sama persis akan langsung selesai. Tombol **Clear saved videos**
mengosongkan cache itu. Video disimpan di folder per-pengguna, tidak pernah di
sebelah program yang terpasang:

| OS      | Video hasil render tersimpan di                                |
| ------- | ---------------------------------------------------------------- |
| Windows | `%APPDATA%\manim-made-simple\videos`                             |
| Linux   | `~/.config/manim-made-simple/videos`                             |
| macOS   | `~/Library/Application Support/manim-made-simple/videos`         |

## Jalankan di browser

Installer bukan satu-satunya cara. Aplikasi ini juga bisa dijalankan langsung
dari hasil clone repositori ini dan dibuka di browser biasa, hanya di komputer
Anda sendiri:

```bash
git clone https://github.com/RayDitya12/manim-made-simple.git
cd manim-made-simple
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # Linux/macOS
pip install -r requirements.txt
python -m backend.app.main
```

Lalu buka `http://127.0.0.1:8000/` di browser. Antarmukanya sama persis dengan
aplikasi desktop — formulir, pemutar, dan video tersimpan yang sama — dan
servernya hanya mendengarkan `127.0.0.1`, jadi tidak ada apa pun yang keluar
dari mesin Anda. Butuh Python 3.11 atau lebih baru; `ffmpeg` di `PATH` akan
dipakai kalau ada, dan aplikasi memakai encoder bawaannya kalau tidak ada. Di
Linux, langkah instalasi mengompilasi dua paket, jadi header yang terdaftar di
[Persiapan pengembangan](#persiapan-pengembangan) harus sudah terpasang dulu.
Bedanya dengan installer: server Anda jalankan dan hentikan sendiri, dan
pembaruan cukup `git pull`, bukan unduhan baru.

## Masalah yang diketahui

- **Installer tidak bertanda.** Peringatan Windows SmartScreen dan positif palsu
  antivirus mungkin muncul pada installer Windows yang tidak code-signed, dan macOS
  memblokir aplikasi tak bertanda sampai Anda menekan "Open Anyway". Code signing
  bukan bagian dari v1.
- **macOS belum terverifikasi.** Belum ada yang membuka build macOS di Mac bersih.
  `pycairo` di payload dikompilasi terhadap Cairo milik Homebrew dengan path absolut,
  jadi Mac tanpa Homebrew di `/opt/homebrew` bisa gagal saat start. CI hanya membuktikan
  interpreter bawaan bisa merender video di mesin pembangun, tidak lebih.
- **Ukuran installer.** Sekitar 300 sampai 380 MB per platform, karena runtime Python
  dan FFmpeg dibundel.
- **Tidak ada pembaruan otomatis.** Ambil versi baru manual dari halaman release.
- **Pemutaran video transparan.** Browser (terutama Safari) memutar WebM ber-alpha
  tidak konsisten, jadi aplikasi menampilkan pratinjau render transparan di atas pola
  kotak-kotak dan menawarkan filenya untuk diunduh.

## Dokumentasi

- [`README.md`](README.md) — panduan ini dalam bahasa Inggris
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — cara menjalankan kodenya dan mengirim pull request
- [`LICENSE`](LICENSE) — MIT

## Persiapan pengembangan

Butuh Python 3.11 atau lebih baru.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # Linux/macOS
pip install -r requirements-dev.txt
```

Di Linux, perintah terakhir mengompilasi `pycairo` dan `manimpango` karena PyPI tidak
punya wheel Linux untuk keduanya, jadi header-nya harus ada dulu:
`sudo apt install build-essential pkg-config libcairo2-dev libpango1.0-dev`.

Jalankan pemeriksaannya:

```bash
ruff check .
ruff format --check .
pytest -q
```

Jalankan backend dan tanyakan apa yang bisa dilakukan mesin ini:

```bash
python -m backend.app.main            # menyajikan http://127.0.0.1:8000
curl http://127.0.0.1:8000/api/health  # pemeriksaan mandiri lingkungan
curl http://127.0.0.1:8000/api/options # nilai dan batas yang diizinkan untuk formulir
```

Server yang sama juga menyajikan antarmukanya: buka `http://127.0.0.1:8000/` di
browser, isi formulirnya, dan tekan **Buat**. Formulir dibangun dari
`/api/options`, jadi pilihan dan batasnya persis yang ditegakkan backend ini.

Jalankan hal yang sama di dalam cangkang desktop Electron:

```bash
cd desktop
npm install
npm start
```

Cangkangnya memilih port loopback acak yang bebas, menjalankan lingkungan Python
milik repository ini sebagai backend di port itu, menunggu `/api/health`, lalu
membuka jendelanya. Menutup jendela juga menghentikan proses backend; tidak perlu
terminal kedua. `MTS_PYTHON` menentukan interpreter yang dipakai.

Buktikan pengaturan keamanan jendelanya di mesin Anda sendiri:

```bash
cd desktop
npm run security-check   # mencetak satu baris per aturan, keluar non-nol jika ada yang gagal
```

Pemeriksaan ini membuka jendela Electron sungguhan dan meminta mereka melakukan hal
yang tidak boleh dilakukan sebuah renderer: menjalankan skrip inline atau remote,
memanggil `eval`, mencapai jaringan atau disk lokal, membaca Node dari halaman, dan
bernavigasi ke halaman yang bukan milik aplikasi. Kebijakan yang diuji adalah yang
dikirim backend, dibaca dari `backend/app/webui.py`, dan dua jendela kontrol
menunjukkan setiap probe memang bisa melaporkan keberhasilan.

Render sebuah video dan pantau job-nya:

```bash
curl -X POST http://127.0.0.1:8000/api/render \
  -H 'Content-Type: application/json' \
  -d '{"text":"Hello World","animation":"typewriter"}'
# {"job_id":"76fd1a76...","cached":false}

curl http://127.0.0.1:8000/api/jobs/76fd1a76...
# {"job_id":"...","status":"done","video_url":"/api/videos/<sha256>-480p-15fps.mp4","error":null}
```

Ambil video yang dilaporkan job:

```bash
curl -O http://127.0.0.1:8000/api/videos/<sha256>-480p-15fps.mp4   # streaming, dan menjawab Range
curl -I "http://127.0.0.1:8000/api/videos/<sha256>-480p-15fps.mp4?download=1"
# content-disposition: attachment; filename="<sha256>-480p-15fps.mp4"
```

Hanya nama yang dihasilkan aplikasi ini yang bisa dilayani: namanya harus cache key
64 karakter, salah satu id resolusi-dan-frame-rate (mis. `480p-15fps` atau
`1080p-60fps`), dan `.mp4` (atau `.webm` untuk render transparan). Selain itu (termasuk `../` dalam
ejaan apa pun) ditolak dengan `400 {"error":{"code":"video_name_invalid", ...}}`
sebelum sistem file disentuh.

Server ini juga hanya menjawab header `Host` loopback, dan menyebut origin di CORS
hanya untuk `http://127.0.0.1:*` atau `http://localhost:*`. Halaman web yang sedang
dikunjungi pengguna tidak bisa mengendalikan backend lewat mesin si pengunjung:
permintaannya ditolak dengan `400 {"error":{"code":"host_not_allowed", ...}}`
sebelum rute mana pun jalan.

Video hasil render di-cache di direktori data per-pengguna dan dipakai ulang jika
parameternya sama. `MTS_DATA_DIR` menentukan lokasinya; tanpa variabel itu, default
OS yang dipakai (`%LOCALAPPDATA%\manim-made-simple` di Windows,
`~/.local/share/manim-made-simple` di Linux,
`~/Library/Application Support/manim-made-simple` di macOS). Aplikasi desktop
mengisinya dengan folder `userData` miliknya sendiri, jadi video tidak pernah mendarat
di sebelah program yang terpasang.

Dua hal mengosongkan folder itu. Saat start, aplikasi menghapus video cache yang lebih
tua dari tujuh hari, dan antarmuka punya tombol **Clear saved videos** yang menghapus
sisanya:

```bash
curl -s -X POST http://127.0.0.1:8000/api/cache/clear
# {"removed":2}
```

Hanya berkas bernama buatan aplikasi ini yang dihapus: log render di `videos/logs/`
dan segala yang lain di folder itu tetap ada, dan klip yang masih dipegang program lain
dilewati. Pengaturan yang diingat antarmuka tersimpan di `settings.json` di sebelah
video itu, bukan di penyimpanan browser, jadi membersihkan cache tidak pernah
mengosongkan formulir dan ingatannya bertahan meski aplikasi desktop membuka port
acak baru di tiap jalankan.

### Runtime bawaan

Aplikasi terpasang tidak pernah memakai Python atau FFmpeg milik pengguna, jadi
keduanya diambil ke `resources/`:

```bash
python scripts/fetch_runtimes.py        # windows, linux atau macos, default mesin ini
resources\python\python.exe -m manim --version   # Manim Community 0.22.1
```

Kedua runtime mempertahankan tata letak platform aslinya di dalam `resources/`: arsip
Windows menaruh `python.exe` di puncak pohonnya, yang Linux dan macOS menestnya sebagai
`bin/python3`, dan encoder macOS datang sebagai satu berkas yang oleh skrip ditempatkan
sendiri ke `ffmpeg/bin/`.

Skripnya mengunduh python-build-standalone (MPL-2.0) dan build FFmpeg (FFmpeg-Builds,
GPL-3.0; di macOS build GPL yang sama di dalam `imageio-ffmpeg`, bungkus BSD-2-Clause,
karena FFmpeg-Builds tidak menerbitkan berkas macOS), memeriksa setiap arsip terhadap
SHA-256 — dipin untuk tag Python, dibaca dari `checksums.sha256` milik hulu atau dari
PyPI untuk FFmpeg — mengekstraknya ke `resources/python` dan `resources/ffmpeg`,
memasang `requirements.txt` ke Python itu, dan mencatat hasilnya di
`resources/manifest.json`. Di Linux, pemasangan itu berarti mengompilasi `pycairo` dan
`manimpango`, jadi `build-essential pkg-config libcairo2-dev libpango1.0-dev` harus
terpasang dulu; jika tidak, skrip menjawab `build_tools_missing` dan menyebut
nama-namanya. Tidak ada apa pun di `resources/` atau `downloads/` yang di-commit; hasil
unduhan yang sudah selesai dibiarkan oleh jalannya berikutnya, dan `--force` mengulang
semuanya dari awal.

`resources/ffmpeg/bin/ffmpeg` adalah yang ditunjuk `MTS_FFMPEG` di build terpasang, dan
`resources/python` adalah yang dipakai cangkang Electron untuk memulai backend di sana.
Pengaturan itu satu aturan, bukan konvensi: ketika cangkang juga menyetel
`MTS_PACKAGED=1`, backend menolak sama sekali `ffmpeg` yang ditemukan di `PATH`, jadi
bundel yang rusak melaporkan `ffmpeg_missing` alih-alih diam-diam meminjam program dari
mesin. Tanpa `MTS_PACKAGED`, alur terminal di atas mempertahankan fallback `PATH`-nya.
macOS punya dua entri, `--platform macos-arm64` dan `--platform macos-x64`. Encodernya
tidak bisa datang dari FFmpeg-Builds yang sama sekali tidak menerbitkan berkas macOS,
jadi skrip mengambil biner FFmpeg dari wheel `imageio-ffmpeg`: build GPL yang sama
dengan `--enable-libx264`, yang dibutuhkan komposit gradasi, dipin per versi dan
diperiksa terhadap catatan SHA-256 PyPI untuknya.

### Installer Windows

`desktop/` membangunnya dengan electron-builder (NSIS). Ambil runtime-nya dulu, lalu:

```bash
cd desktop
npm install
npm run build:win    # desktop/dist/manim-made-simple-<versi>-win-x64.exe
```

Installer membawa segala yang dipakai aplikasi untuk merender, jadi mesin tempatnya
mendarat tidak butuh Python maupun FFmpeg. Isi folder `resources`-nya:

| Path                                                       | Keterangan                                                                |
| ---------------------------------------------------------- | ------------------------------------------------------------------------- |
| `python/`                                                  | python-build-standalone dengan Manim dan dependensi backend               |
| `ffmpeg/bin/ffmpeg.exe`                                    | encodernya; `ffplay` dan `ffprobe` tidak ikut karena tidak ada yang membacanya |
| `backend/`, `ui/`, `scripts/check_env.py`, `app_meta.json` | aplikasinya sendiri, dalam tata letak selevel yang sudah dipakai backend  |
| `manifest.json`                                            | build runtime mana yang diambil, beserta SHA-256-nya                      |

Cangkang memulai interpreter itu dengan path absolut dan memberi backend
`MTS_PACKAGED=1` dan `MTS_FFMPEG`, jadi tidak ada yang dicari lewat `PATH`, dan layar
pemeriksaan mandiri menyebut tiga program yang benar-benar dijalankan instalasi itu.
`npm run runtime-check` membuktikan tata letak tersebut; dengan
`--resources <instal>\resources` pemeriksaannya mengaudit satu instalasi sungguhan
berkas demi berkas.

Pemasangan bersifat per-pengguna (`%LOCALAPPDATA%\Programs\Manim Made Simple`) dan
tanpa hak administrator; `installer.exe /S` senyap tidak membuka jendela.
Mencopot instalasi membiarkan video hasil render di `%APPDATA%\manim-made-simple` apa
adanya, karena itu karya pengguna, bukan berkas aplikasi.

Build ini tidak code-signed, jadi Windows SmartScreen memberi peringatan pada jalan
pertama dan sebagian antivirus menandai installer NSIS tanpa tanda. Signing adalah
urusan persiapan rilis berbayar, bukan kode ini.

### AppImage Linux

Payload yang sama, dibangun di Linux:

```bash
sudo apt install build-essential pkg-config libcairo2-dev libpango1.0-dev
python3 scripts/fetch_runtimes.py --platform linux
cd desktop
npm install
npm run build:linux    # desktop/dist/manim-made-simple-<versi>-linux-x86_64.AppImage
```

Tidak ada yang berubah pada payload selain nama kedua programnya, karena itulah
keduanya ditempatkan per platform:

| Path                                                       | Keterangan                                                                |
| ---------------------------------------------------------- | ------------------------------------------------------------------------- |
| `python/bin/python3`                                       | python-build-standalone dengan Manim dan dependensi backend               |
| `ffmpeg/bin/ffmpeg`                                        | encodernya; `ffplay` dan `ffprobe` tidak ikut karena tidak ada yang membacanya |
| `backend/`, `ui/`, `scripts/check_env.py`, `app_meta.json` | aplikasinya sendiri, dalam tata letak selevel yang sudah dipakai backend  |
| `manifest.json`                                            | build runtime mana yang diambil, beserta SHA-256-nya                      |

**Cairo dan Pango tidak dibawa di dalam AppImage.** `pycairo` dan `manimpango`
dikompilasi terhadap pustaka milik distribusi itu sendiri, dan `ldd` pada modul yang
sudah jadi meminta loader mencari `libcairo.so.2`, `libpango-1.0.so.0`,
`libpangocairo-1.0.so.0` dan `libpangoft2-1.0.so.0`, plus GLib, HarfBuzz, fribidi,
libthai, FreeType, Fontconfig dan pixman di belakangnya. Tidak ada langkah pasang
tambahan untuk itu, karena cangkangnya sendiri membutuhkan berkas yang sama: biner
`manim-made-simple` di dalam AppImage terhubung ke `libgtk-3.so.0` dan tepat empat
soname `libcairo` dan `libpango` tersebut. Apa pun yang bisa memulai jendelanya punya
yang diminta Manim, dan distribusi tanpa GTK sama sekali, seperti server headless,
bukan target yang didukung. Interpreter bawaannya adalah
bagian yang mandiri: `ldd` padanya hanya menyebut loader dan `libc`, `libm`, `libdl`,
`libpthread`, `librt` dan `libutil` milik glibc.

Jalankan dengan `./manim-made-simple-<versi>-linux-x86_64.AppImage`. Di sistem tanpa
pustaka FUSE2, `--appimage-extract-and-run` menjalankan payload yang sama tanpa
mount. Video hasil render mendarat di `~/.config/manim-made-simple/videos`, dan
menghapus AppImage-nya membiarkan video itu tetap ada. Build ini tidak ditandatangani.

### Disk image macOS (eksperimental)

macOS belum platform yang didukung. CI membangun disk image untuk Apple silicon dan
Intel, dan merender satu video sungguhan di masing-masing dengan interpreter dan
encoder milik payload itu sendiri. Sebatas itu: belum ada yang mengerjakan proyek ini
membuka salah satu image itu di Mac, jadi tidak ada apa pun di bawah ini yang menjadi
janji bahwa jendela aplikasi menyala di sana. Build-nya ditandai allowed-to-fail, yang
berarti job macOS yang merah tidak pernah menghentikan rilis Windows atau Linux.

Payload yang sama, dibangun di Mac:

```bash
brew install cairo pkg-config           # pycairo tidak punya wheel macOS, lihat catatan di bawah
python3 scripts/fetch_runtimes.py --platform macos-arm64   # atau macos-x64
python3 scripts/smoke_render.py       # satu klip dirender payload-nya, media/smoke/
cd desktop
npm install
npm run build:mac:arm64      # desktop/dist/manim-made-simple-<versi>-mac-arm64.dmg
```

| Path                                                       | Keterangan                                                                |
| ---------------------------------------------------------- | ------------------------------------------------------------------------- |
| `python/bin/python3`                                       | python-build-standalone dengan Manim dan dependensi backend               |
| `ffmpeg/bin/ffmpeg`                                        | encodernya, diambil dari wheel `imageio-ffmpeg`                            |
| `backend/`, `ui/`, `scripts/check_env.py`, `app_meta.json` | aplikasinya sendiri, dalam tata letak selevel yang sudah dipakai backend  |
| `manifest.json`                                            | build runtime mana yang diambil, beserta SHA-256-nya                      |

Dua hal membuat build ini tidak pasti, dan log CI mencetak bukti untuk keduanya
alih-alih berdebat tentangnya:

- **Cairo.** `pycairo` adalah dependensi Manim, dan PyPI tidak pernah menerbitkan
  wheel macOS untuknya, jadi interpreter bawaan mengompilasinya terhadap Cairo
  milik Homebrew. Log build menunjukkan apa yang diminta modul hasil kompilasi:
  `otool -L` pada `cairo/_cairo.cpython-311-darwin.so` menyebut
  `/opt/homebrew/opt/cairo/lib/libcairo.2.dylib`, path absolut ke dalam Homebrew.
  Mac yang tidak punya Homebrew di lokasi itu tidak bisa memuatnya, dan itu hal
  pertama yang perlu dicek jika aplikasi berhenti saat start. Langkah render pada
  job itu berjalan di mesin yang sama, tempat Homebrew terpasang, jadi buktinya
  hanya bahwa payload bisa menggambar frame — bukan apa pun tentang Mac tanpa
  Homebrew. Encoder bukan salah satu risiko ini: setiap job membawa FFmpeg yang
  dikonfigurasi dengan `--enable-gpl --enable-libx264` dan menulis klip yang dibaca
  kembali oleh FFmpeg sebagai `Video: h264 (High)`.
- **Signing.** Tidak ada sertifikat Apple, jadi aplikasinya unsigned dan tidak
  dinotariskan. macOS tidak akan memulai aplikasi ini pada peluncuran pertama.

Untuk membukanya anyway:

1. Klik ganda `.dmg` dan seret **Manim Made Simple** ke Applications.
2. Coba buka satu kali; macOS melaporkan aplikasi ini dari pengembang yang tidak
   dikenal.
3. Buka **System Settings**, lalu **Privacy & Security**, dan gulir ke pesan tentang
   Manim Made Simple.
4. Tekan **Open Anyway**, lalu konfirmasi. Setelah itu aplikasi terbuka seperti biasa.

Video hasil render masuk ke `~/Library/Application Support/manim-made-simple/videos`,
dan menghapus aplikasinya membiarkan video itu tetap ada di sana.

## Rilis

Satu angka, ditulis di tiga berkas: `app_meta.json` (yang dilaporkan aplikasi saat
berjalan, dan bagian dari cache key), `desktop/package.json` (yang dipakai
electron-builder untuk nama installer) dan `pyproject.toml`.
`.github/workflows/release.yml` jalan pada tag berbentuk `v0.1.0` atau `v0.1.0-rc1`
dan membaca angka itu dari tag:

1. Naikkan tiga berkas itu dalam satu pull request.
2. Merge, lalu tag commit yang mendarat di `main`: `git tag v0.1.0 && git push origin v0.1.0`.
3. Workflow membandingkan tag dengan isi berkas, membangun installer NSIS dan
   AppImage (plus image macOS yang allowed-to-fail), merender satu video sungguhan
   dengan setiap payload sebelum payload itu dirakit menjadi berkas, dan melampirkan
   hasilnya ke GitHub Release yang dinamai oleh tag.

Tag yang tidak cocok dengan angka di berkas, atau yang menyebut placeholder
pengembangan `0.0.0`, menghentikan run sebelum satu installer pun dibangun. Ajukan
pertanyaan yang sama secara lokal:

```bash
python scripts/release_version.py v0.1.0-rc1   # exit 0 ketika pohon kerja siap untuk tag itu
```

Akhiran seperti `-rc1` menerbitkan rilis dengan tanda prerelease. Tidak ada installer
yang code-signed atau dinotariskan, jadi peringatan di bagian-bagian di atas berlaku
untuk semua yang dibawa sebuah rilis.

## Tata letak repository

- `backend/` — aplikasi FastAPI, template scene Manim yang tetap, font bawaan, test
- `ui/` — frontend HTML/CSS/JS polos dengan locale Inggris dan Indonesia
- `desktop/` — cangkang Electron
- `scripts/` — helper pengambil runtime dan pembangun
- `.github/workflows/` — CI, build macOS allowed-to-fail, dan alur rilis

## Lisensi

Aplikasi ini berada di bawah [MIT License](LICENSE). Komponen yang dibawanya
mempertahankan lisensinya masing-masing:

- Font bawaan: SIL Open Font License, setiap teks lisensinya di
  `backend/fonts/LICENSES/`.
- python-build-standalone: MPL-2.0.
- Build FFmpeg: GPL-3.0 (di macOS biner GPL yang sama, diambil dari wheel
  `imageio-ffmpeg`, bungkus BSD-2-Clause).
- Electron dan Chromium di dalamnya: MIT / bergaya BSD, sebagaimana dibawa proyek
  Electron.

Nama Manim serta merek Manim Community dan 3Blue1Brown adalah milik pemiliknya
masing-masing; proyek ini memakai Manim sebagai pustaka dan tidak didukung oleh mereka.


## Riwayat

Aplikasi ini dikembangkan secara privat, dalam langkah-langkah kecil yang teruji,
lalu dipublikasikan pada v0.1.0 — karena itu riwayat publiknya dimulai dari satu commit.
