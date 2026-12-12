# Panduan & Dokumentasi Game: AI Labyrinth — Sunnyside Isle

Dokumen ini menjelaskan objektif utama game, alur permainan langkah demi langkah, serta daftar fitur gameplay, sistem AI, dan integrasi LLM/MCP yang tersedia di dalam proyek.

---

## 1. Objektif Utama Game

Game 2D top-down ini menggabungkan petualangan RPG persiapan ekspedisi di **Pulau Sunnyside** (`86 x 48` tile / `2752 x 1536` px) dengan simulasi algoritma Kecerdasan Buatan:

1. **Objektif Ekspedisi Utama (`(boss_defeated)`)** — *sesuai [data/planning/expedition.problem](file:///mnt/kuliah/smt3/AI/Game%20AI/data/planning/expedition.problem#L157-L159)*:
   - Mempersiapkan Hero (`HP 100/100`, `Mana 2/2`, modal awal `20 Koin`, perlengkapan dasar `Pedang Biasa` & `Kain`).
   - Mengumpulkan koin, bahan tempa, ramuan penyembuh, dan perlengkapan tempur yang lebih kuat.
   - Menempa **Kunci Gerbang Bos** di Bengkel Desa untuk membuka segel menuju area **`SKELETON OVERLORD`**.
   - Lolos batasan loadout (**CSP**: Anggaran `<= 10`, Beban `<= 10`) dan mengalahkan **`SKELETON OVERLORD`** dalam pertarungan turn-based.
2. **Sisi Dungeon Overseer & Eksplorasi AI**:
   - Pemain juga dapat berperan sebagai *Overseer* menggunakan Build Mode (`[T]`) untuk menempatkan `Fire Trap`, `Ice Trap`, dan `Ice Monster` sesuai batasan kapasitas energi (`20`) serta memantau 6+ modul AI secara langsung lewat Debug Overlay & Panel Terpadu.

---

## 2. Alur Bermain (Game Ini Harus Ngapain?)

### Tahap 1 — Kumpulkan Sumber Daya & Koin di Pulau
Jelajahi Desa Sunnyside & wilayah sekitarnya (`WASD`/Panah atau **Click-to-Move A\*** dengan klik kiri tanah / klik kanan mouse):
- **Bertani di Ladang**: beli `Benih Lobak` (`5 koin`) atau `Benih Gandum` (`4 koin`) di Toko Desa → pergi ke petak ladang → tekan `[E]` untuk menanam, menyiram (mempercepat tumbuh), dan memanen (`radish` laku `10 koin`, `wheat` laku `8 koin`). Lobak juga dipakai untuk meracik potion.
- **Beternak**: dekati Kandang Ayam untuk mengambil telur (`egg`, `6 koin`) dan Padang Sapi untuk memerah susu (`milk`, `12 koin`) dengan `[E]`.
- **Memancing (`[E]`)**: tersedia 5 spot air (`Spot A`–`Spot E`) di sungai, danau, muara, pantai tenggara, dan tanjung timur (`fish` laku `15 koin`, `rare_fish` laku `60 koin`).
- **Tebang Pohon & Tambang Batu (`[E]`)**: kumpulkan minimal **1 Kayu** dan **1 Batu** sebagai bahan pembuatan Kunci Gerbang Bos (kelebihannya bisa dijual masing-masing `5 koin`).
- **Basmi Goblin di Luar Desa**: area dalam desa aman (`VILLAGE_SAFE_ZONE_RECT`), sedangkan di luar desa berkeliaran minion Goblin. Serang menggunakan `[SPACE]` atau klik kiri langsung ke musuh.
- **Perintah ke Asisten (`[F12]` → Chat)**: jika menjalankan mode MCP (`tools/run_demo.py`), kamu bisa menyuruh NPC **Asisten** lewat chat untuk mengawalmu, membelikan item di toko, memanen ladang, atau memburu Goblin.

### Tahap 2 — Belanja, Upgrade Gear, & Crafting di Desa
1. **Toko Desa (`[E]`)**:
   - Tab **JUAL HASIL**: tukarkan panen, telur, susu, ikan, kayu, atau batu menjadi koin.
   - Tab **BELI BARANG**: beli `Botol Kosong` (`8 koin`), senjata (`Belati Cepat` `25 koin`, `Kapak Berat` `35 koin`, `Tongkat Api` `40 koin`), zirah (`Kulit` `20 koin`, `Besi` `45 koin`), jimat (`Jimat Vitalitas`, `Jimat Kritikal`, `Jimat Penawar`, dll.), atau consumable (`Potion Ekstra`, `Perisai Kertas`, `Bom Asap`).
2. **Bengkel Desa (`[E]`)**:
   - `[1] Perlengkapan Tempur`: pasang senjata & zirah terbaik yang dimiliki di tas.
   - `[2] Kunci Gerbang Bos`: tempa menggunakan **1 Kayu + 1 Batu**.
   - `[3] Ramuan Merah (Potion)`: racik menggunakan **1 Lobak + 1 Botol Kosong** (memulihkan `+30 HP` saat battle).
3. **Ranjang & Papan Cuaca (`[E]`)**:
   - Gunakan Ranjang di rumah warga untuk memulihkan **100% HP**.
   - Baca Papan Ramalan Cuaca (1x per hari) untuk memperbarui probabilitas banjir (*Bayesian Update*).

### Tahap 3 — Persiapan CSP Loadout & Lawan `SKELETON OVERLORD`
1. Pergi ke Gerbang Besi menuju `SKELETON OVERLORD` di sisi timur peta dan tekan `[E]` saat sudah memiliki Kunci Gerbang Bos.
2. Masuk ke layar **Persiapan Battle (`STATE_BATTLE_PREP`)**:
   - Pilih 4 slot loadout (`WEAPON`, `ARMOR`, `CHARM`, `CONSUMABLE`) dengan syarat total **Cost `<= 10`** dan **Weight `<= 10`**.
   - Tekan `[S]` jika ingin **LoadoutCSPSolver** mencarikan rekomendasi kombinasi optimal otomatis.
3. Tekan `[Enter]` untuk memulai **Turn-Based Battle**:
   - Giliran Hero: `[1] ATTACK` (`18–24 DMG`), `[2] POTION` (`+30 HP`), `[3] DEFEND` (kurangi damage masuk `60%`, atau `30%` terhadap `HEAVY_ATTACK`).
   - Giliran Boss: ditentukan secara real-time oleh **Minimax + Alpha-Beta Pruning** (`ATTACK`, `HEAVY_ATTACK` `36 DMG` cooldown 3 giliran, `DEFEND`, `HEAL` `+20 HP` maks 2x).
   - Mengalahkan Boss menandai ekspedisi selesai (`boss_defeated = True`).

---

## 3. Daftar Fitur Lengkap di Dalam Game

### A. Fitur Gameplay & Dunia
- **Open-World Interaktif**: Peta pulau `86x48` tile dengan minimap real-time, nama wilayah dinamis, jam dunia (`WorldClock`), kincir angin & cerobong beranimasi, serta sistem cuaca & risiko banjir.
- **Inventori (`[I]`)**, **Toko Desa (`[E]`)**, dan **Bengkel Desa (`[E]`)**: lengkap dengan tooltip detail item, perbandingan stok, dan crafting.
- **Build Mode Dungeon Overseer (`[T]` / `[1..3]`)**:
  - `[1]` `Fire Trap` (energi `2`, `15 DMG`)
  - `[2]` `Ice Trap` (energi `2`, `9 DMG` + efek lambat)
  - `[3]` `Ice Monster` (energi `5`, patroli & mengejar Hero)
  - Kapasitas energi total Core: `20`.
- **Multi-Kontrol Hero**:
  - **Manual**: `WASD` / Panah.
  - **Click-to-Move (gaya MOBA/Dota)**: Klik Kiri pada tanah atau Klik Kanan (`RMB`) menampilkan highlight tile rute A\* dan menggerakkan Hero ke titik tersebut.
  - **AI Autopilot (`[TAB]` / `[F9]`)**: Hero menjalankan rencana ekspedisi STRIPS Weighted A\* secara otomatis (`OFF` → `ADVISOR` → `AUTO`), bisa dijalankan per langkah dengan `[N]` dan dijeda dengan `[F10]`.

### B. Fitur Kecerdasan Buatan & Debug Overlay
1. **Debug Overlay Kartu Sudut (`[F1]`–`[F4]` & `Shift+F12`)**:
   - `[F1]` **Pathfinding**: Visualisasi tile `OPEN`/`CLOSED`/`PATH`, node diekspansi, biaya langkah, waktu komputasi, heuristik `Manhattan |dx|+|dy|`, siklus detail `[V]` (`L1`..`L4`), serta `Shift+F1` **Collision Editor**.
   - `[F2]` **CSP Placement Check**: Validasi aturan `R1` (jalur tidak terblokir), `R2` (jarak 4-tetangga), `R3` (kapasitas energi `20`), preview validitas kursor, dan `Shift+F2` spawn points.
   - `[F3]` **Local Search (Simulated Annealing)**: Optimasi layout via `[O]` maupun tuning bobot Boss selama battle; menampilkan suhu `T`, rasio terima/tolak, delta skor, dan sparkline `Current vs Best`.
   - `[F4]` **Minimax + Alpha-Beta Pruning**: Perbandingan jumlah node *Alpha-Beta vs Pure Minimax*, efisiensi pemangkasan, skor kandidat aksi root, dan mini-pohon keputusan (aktif baik dalam mode `PREVIEW` saat eksplorasi maupun `LIVE` saat battle).
2. **Panel Terpadu Sisi Kanan (`[F7]`, `[F8]`, `[F12]`)**:
   - **Tab 0 (`[F7] Plan`)**: Inspektor rencana **STRIPS WA\*** (`w = 1.5`), target subgoal, aksi aktif, serta status replanning `< 20ms`.
   - **Tab 1 (`Heur.`)**: Perbandingan benchmark heuristik perencanaan (`h_max`, `h_level`, `h_FF`, *Helpful Actions*).
   - **Tab 2 (`HTN`)**: Aktivitas dekomposisi tugas hierarkis NPC desa (**Pak Tani** & **Kang Penggiling**).
   - **Tab 3 (`[F8] DUU`)**: *Decisions Under Uncertainty* — Inferensi Bayes untuk deteksi Goblin biasa vs elit, probabilitas banjir, serta kalkulasi kebijakan risiko **MEU** (`ENGAGE`, `EVADE`, `HEAL`).
   - **Tab 4 (`[F12] LLM/MAS`)**: Panel integrasi **MCP Server + Multi-Agent System + LLM**.

### C. Fitur Asisten Pemain, Agen NPC Desa & MCP (`tools/run_demo.py`)
Jika game dijalankan melalui peluncur terpadu:
```bash
.venv/bin/python tools/run_demo.py
```
(atau dengan env `LLM_OPENAI_URL`, `LLM_API_KEY`, `LLM_MODEL` untuk mode LLM nyata, maupun `--provider scripted` tanpa API key):
- Server MCP (`127.0.0.1:8765`) membuka 3 endpoint terisolasi:
  - **`/farmer` (Pak Tani)**: menjalankan skill HTN ladang/ternak (`manage_farm`, `care_animals`) serta bermain strategi harga pasar (`JAGA` / `BANTING`).
  - **`/miller` (Kang Penggiling)**: menjalankan siklus penggilingan (`mill_cycle`) dan negosiasi harga benih.
  - **`/assistant` (Asisten Petualang)**: karakter asisten di dunia yang dapat diperintah langsung lewat chat untuk `follow_player`, `buy_item`, `hunt_goblin`, atau `harvest_farm`.
- **Kontrak & Chat (`Tab 4 [F12]`)**:
  - `[1]` Mulai kontrak pasokan desa 3 batch (diawasi koordinator deterministik Penjaga Toko).
  - `[0]` Reset papan kontrak & chat.
  - `[Enter]` Aktifkan kotak chat untuk mengirim perintah ke `@tani`, `@kang`, `@asisten` / `@rekan`, atau `@semua`.

---

## 4. Referensi Pintasan Cepat

Ringkasan lengkap seluruh tombol kontrol tersedia di [docs/KEYMAP.md](file:///mnt/kuliah/smt3/AI/Game%20AI/docs/KEYMAP.md), panduan skenario demo di [docs/DEMO_SCRIPT.md](file:///mnt/kuliah/smt3/AI/Game%20AI/docs/DEMO_SCRIPT.md), dan konfigurasi env LLM di [docs/SETUP.md](file:///mnt/kuliah/smt3/AI/Game%20AI/docs/SETUP.md).

