# Keymap Game Eldoria: Sunnyside Isle

## Global & Display
- `F11` / `Alt+Enter`: Toggle fullscreen <-> windowed (selalu aktif termasuk saat modal & mode ketik).
- `Esc`: Tutup modal / batalkan Click-to-Move / konfirmasi kabur battle / keluar mode ketik Tab 4 / keluar game.

## Eksplorasi
- `WASD` / `Arrow Keys`: Gerak Hero manual (nonaktif otomatis saat `text_input_active` di Tab 4).
- `Klik Kiri (tanah) / Klik Kanan (RMB)`: Click-to-Move A* ke tile tujuan.
- `Klik Kiri di Musuh (LMB Musuh)`: Serang goblin terdekat.
- `Space`: Serang goblin terdekat.
- `E`: Interaksi dengan objek / NPC terdekat (Toko, Bengkel, Ladang, Kandang, Kincir, Memancing).
- `Tab`: Toggle Manual <-> Autopilot Hero.
- `1`, `2`, `3`: Pilih tool build mode (`fire_trap`, `ice_trap`, `ice_monster`) saat Tab 4 tidak aktif.
- `V`: Siklus tingkat detail overlay Pathfinding F1 (`L1`..`L4`).
- `T` / `B` / `I`: Toggle Build Mode (`T`/`B`) / Inventori (`I`).
- `R`: Reset game (hanya saat Tab 4 tertutup; pada Tab 4 tombol `R` dikonsumsi tanpa efek).

## Panel Inspeksi AI & Debug Overlay
- `F7`: Buka/tutup Panel Terpadu Tab 0 (`[F7] Plan` - STRIPS WA* & PlanMonitor).
- `F8`: Buka/tutup Tab 3 (`[F8] DUU` - Inferensi Bayes & MEU).
- `F9`: Toggle mode Automated Planner (`OFF` -> `ADVISOR` -> `AUTO`).
- `F10`: Jeda/lanjutkan Autopilot.
- `F12`: Buka/tutup Tab 4 (`[F12] LLM/MAS` - Kontrak Pasokan Desa & Agen MCP). Jika sedang mengetik di kotak chat Tab 4, `F12` sekaligus membatalkan mode ketik.
- `Shift+F12`: Toggle seluruh Debug Overlay di sisi kanan (`F1..F4`).
- `F1..F4`: Toggle overlay Pathfinding / CSP / Local Search / Minimax (dengan `Shift+F1` atau `M` untuk Editor Map / Collision Editor, `Shift+F2` untuk spawn points).

## Tab 4 LLM/MAS (`--mcp-bridge` / `--mcp-server`)
- `1`: Pada mode `--companions` (default `run_demo.py`), mengirim preset demo bergilir (`@semua beli bibit lobak`, `@semua buru goblin`, `@semua panen ladang`); pada mode kontrak desa lama (`--legacy`), memulai Kontrak Pasokan Desa (`contract.start()`).
- `0`: Reset seluruh order/asisten (atau reset kontrak pada mode `--legacy`).
- `L` (atau klik pill `Chat` / `Log`): Toggle tampilan Kartu 2 Tab 4 antara feed percakapan (`Chat`) dan log tool (`Log`).
- `Enter` (atau klik kotak chat): Masuk mode ketik chat `PEMAIN` (mode 2 asisten: `@diki`, `@dipi`, `@a1`/`@a2`, `@asisten1`/`@asisten2`, `@semua`, atau tanpa awalan = `@semua`; mode `--legacy`: `@tani`, `@kang`, `@asisten`, `@semua`; `Enter` saat kotak kosong langsung menutup mode ketik tanpa galat; panah `↑` saat kosong mengisi ulang pesan terakhir).
  - Saat mengetik (`game.text_input_active == True`):
    - `Enter`: Kirim isi chat ke `contract.player_say(...)` dan keluar mode ketik.
    - `Esc` / `F12`: Batalkan mode ketik (`F12` juga menutup panel).
    - `Backspace`: Hapus satu karakter.
    - Tombol lain (termasuk `WASD`, `1`, `0`, `R`) dikonsumsi agar Hero tidak bergerak dan kontrak tidak terpicu.
- `2`, `3`, `4`, `5`, `R`, `C`: Dikonsumsi tanpa efek saat Tab 4 aktif (mencegah bocor ke hotkey/gameplay lain).
- **Lencana Agen (`2. AGEN & CHAT` / `LOG`)**: Pada mode `--companions`, menampilkan 2 pill status (`Diki · LLM|SKRIP|?|off`, `Dipi · ...`); pada mode lama menampilkan `Tani`, `Kang`, `Asisten`. Label sumber (`SKRIP` atau `LLM`) dikirim melalui HTTP header `X-Agent-Label`; tanpa header tersebut, lencana amber `?` ditampilkan.


