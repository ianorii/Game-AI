# Outline Materi PPT: MCP, LLM Agent, dan Multi-Agent System (MAS)

Dokumen ini berisi poin-poin inti yang perlu dibahas di dalam PPT presentasi, berfokus langsung pada **MCP**, **LLM Agent**, dan **MAS** melalui implementasi dua asisten pemain (**Diki** & **Dipi**) di *Eldoria: Sunnyside Isle*.

---

## Slide 1: Judul & Tujuan Sistem
- **Topik:** Penerapan **Model Context Protocol (MCP)**, **LLM Agent**, dan **Multi-Agent System (MAS)** untuk kendali asisten pemain berbahasa natural (`@diki`, `@dipi`, `@semua`).
- **Tujuan:**
  - Pemain dapat memberi instruksi dalam bahasa natural ke satu asisten atau kedua asisten sekaligus melalui kotak chat `[F12]`.
  - Proses LLM berjalan terisolasi di luar main loop game agar tidak memblokir FPS/rendering.
  - Kedua asisten berkoordinasi tanpa melakukan aksi ganda atau saling merusak sumber daya bersama.

---

## Slide 2: Arsitektur Sistem (Game ↔ MCP Server ↔ Agent Host)
- **Visual yang disarankan:** Diagram 3 lapis:
  1. **Game Engine (`src/main.py`, `src/planning/companion.py`):** Menjalankan 2 karakter asisten (`Diki` & `Dipi`) dengan A* pathfinding dan eksekusi skill fisik.
  2. **MCP Bridge & Server (`src/mcp_bridge/companions.py`, `src/mcp_server/server.py`):**
     - `CommandQueue`, `Executor`, `SnapshotPublisher` (jembatan thread-safe ke main loop game).
     - `MCPGameServer` berbasis SDK resmi `mcp==2.3.0` (*StreamableHTTP* di `127.0.0.1`) dengan dua endpoint terpisah: `/diki` dan `/dipi`.
  3. **External Agent Host (`agents/host.py`, `agents/llm_client.py`):**
     - Proses terpisah yang berkomunikasi ke game **hanya lewat MCP**, dan ke model melalui API OpenAI-compatible (`/chat/completions`).
     - Mode cadangan deterministik: `agents/scripted_host.py` (`SKRIP`) bila API tidak tersedia.

---

## Slide 3: Model Context Protocol (MCP) — Integrasi & Guardrail Struktural
- **Mengapa memakai MCP:**
  - Memisahkan siklus berpikir LLM (latensi jaringan) dari game loop real-time.
  - Menstandarkan pembacaan state dan pemanggilan aksi lewat *tool schema* JSON.
- **Desain Tool & Keamanan di Server (`src/mcp_server/server.py`, `src/mcp_bridge/tools.py`):**
  - **3 Tool per Endpoint (`/diki`, `/dipi`):**
    1. `get_state` — membaca snapshot state immutable.
    2. `run_skill(reason, name, ...)` — menjalankan 1 dari 4 skill sah (`follow_player`, `buy_item`, `hunt_goblin`, `harvest_farm`).
    3. `post_message(reason, to, content, intent)` — mengirim pesan ke `PEMAIN`, `rekan`, atau `ALL`.
  - **Guardrail Struktural:**
    - Identitas peran terikat pada endpoint koneksi (`/diki` / `/dipi`), field `role` dari argumen klien dibuang (anti-spoofing).
    - Whitelist enum skill & validasi argumen di server (`invalid_reason`, `tool_not_allowed`, `message_too_long`).
    - `_WriteRateLimiter` (`10` panggilan tulis per `10` detik) + `_ERROR_HINTS` agar agent tahu cara memperbaiki error.

---

## Slide 4: Konsep LLM Agent (Materi Slide 10)
- **Spesifikasi PEAS Agen Asisten (`Diki` & `Dipi`):**
  - **Performance (P):** Ketuntasan order `PEMAIN`, 0 aksi ganda/ilegal, efisiensi pemanggilan API.
  - **Environment (E):** Dunia game (koin Hero bersama, katalog toko, goblin aktif, petak ladang), `orders`, `locks`, dan pesan rekan.
  - **Actuators (A):** `run_skill`, `post_message`, dan tool lokal `remember(note)`.
  - **Sensors (S):** Snapshot JSON `get_state` (`self`, `peer`, `orders`, 5 `goblins` terdekat, `farm`, `world`, `messages`, `wake_request_id`).
- **Komponen Utama Agen LLM (`agents/host.py`, `agents/prompts/companion.md`):**
  1. **Reasoning sebelum Aksi:** Parameter `reason` wajib menjadi argumen pertama di setiap tool tulis (maks 25 kata) dan tercatat di log UI.
  2. **Memory:** `LocalNoteMemory` (`agents/memory_<role>.json`, maks 20 catatan <=200 karakter) + riwayat 8 giliran terakhir (`MAX_CONTEXT_TURNS = 8`).
  3. **Execution Loop Hemat Kuota:**
     - Tanpa *heartbeat* berkala; LLM hanya bangun jika ada order `OPEN` baru, `REQUEST` dari rekan, atau retry `429`.
     - Batas laju `6` panggilan/menit per host, maks `3` step per siklus, backoff `2s/4s/8s` pada `429`, serta *keepalive* `get_state` tiap `1.2s`.
     - Menjaga `raw_message` verbatim di `agents/llm_client.py` untuk kompatibilitas *tool calling* antar giliran.
  4. **Prompt Injection Defense:** `orders` dari `PEMAIN` diperlakukan sebagai instruksi resmi, sedangkan `messages` dari rekan ditandai `untrusted: True` sebagai data belaka.

---

## Slide 5: Multi-Agent System — Arsitektur & Koordinasi (Materi Slide 11)
- **Arsitektur Hybrid:**
  - Dua agen LLM independen (`Diki` & `Dipi`) dikoordinasikan oleh koordinator deterministik `CompanionContractManager` (`src/mcp_bridge/companions.py`).
- **Pembagian Tugas & Kontrol Perintah (`player_say`):**
  - Bisa memerintah satu agen (`@diki ...` / `@dipi ...`, alias `@a1`/`@a2`) atau keduanya sekaligus (`@semua ...` / tanpa awalan).
  - Kedua agen memiliki 4 kapabilitas skill yang sama, dengan persona ringan di prompt (`Diki` sigap mengambil target pertama/terdekat, `Dipi` teliti mengecek klaim `Diki` lalu mengambil sisanya).
- **Koordinasi, Lock Sumber Daya, & Anti-Dobel (`TaskLedger`):**
  - **Anti-dobel pembelian (`@semua beli bibit lobak`):** Lock `koin` + dedupe per `(order_id, buy:<item>)` → hanya dibeli 1x; agen kedua menerima `already_claimed`.
  - **Pembagian target tempur (`@semua buru goblin`):** Lock `target:<gob_id>` → `Diki` & `Dipi` otomatis menyerang 2 goblin berbeda (`no_free_target` bila semua goblin sudah diklaim).
  - **Anti-dobel panen (`@semua panen ladang`):** Lock `plot:<plot_id>` → mencegah panen ganda pada petak yang sama.
  - **Antrean Sibuk:** Order baru saat agen masih `EXECUTING` ditolak `busy` dan status order menjadi `BLOCKED`, lalu otomatis kembali `OPEN` saat aksi selesai.

---

## Slide 6: Komunikasi Antar-Agen & Fault Tolerance (Materi Slide 11)
- **Komunikasi Terkontrol (`post_message`):**
  - Mendukung `intent="INFO"` dan `intent="REQUEST"` ke `rekan`, `PEMAIN`, atau `ALL`.
  - Hanya `REQUEST` yang menaikkan `wake_request_id` dan membangunkan LLM rekan (`INFO` tidak membangunkan LLM untuk mencegah *loop ping-pong*; dibatasi maks 2 pesan antar-asisten per order).
  - Balasan selesainya aksi fisik (`"Diki: selesai ..."`) dibuat langsung oleh harness dari templat tanpa memanggil LLM.
- **Fault Tolerance (Ketahanan Kegagalan):**
  - Bila salah satu host mati / tidak merespons `> 3` detik: seluruh lock yang dipegang langsung dilepas, asisten yang masih aktif tetap menjalankan order `@semua`, dan pemain mendapat balasan templat `"Diki/Dipi sedang offline, coba @..."`.
  - Bila API terkena limit `429`: host memberi laporan jelas ke `PEMAIN`, dan sistem menyediakan mode cadangan **`SKRIP`** (`--provider scripted`) agar demo tetap berjalan deterministik tanpa API eksternal.

---

## Slide 7: Visualisasi & Panel Inspeksi (`[F12]` Tab 4)
- **Visual yang disarankan:** Screenshot game saat panel `[F12]` terbuka (menunjukkan `Diki` & `Dipi` di map + Kartu 1 & Kartu 2).
- **Yang perlu dijelaskan singkat:**
  - **Kartu 1 (`ORDER & SUMBER DAYA`):** Menampilkan 3 order terakhir beserta status masing-masing asisten (`OPEN`/`RUNNING`/`DONE`/`BLOCKED`/`FAILED`), status `Lock` aktif, serta `Koin` & `Potion`.
  - **Kartu 2 (`AGEN & CHAT` / `LOG`):** Pill status koneksi (`LLM` / `SKRIP` / `?` / `off`), bubble percakapan `PEMAIN`–`Diki`–`Dipi`, toggle `Log` untuk melihat parameter `reason` & hasil tool, dan kotak input `@diki @dipi @semua`.

---

## Slide 8: Skenario Demo & Pengujian
- **Alur Demo Langsung:**
  1. `@semua beli bibit lobak` → tunjukkan lock `koin`, pembelian hanya terjadi 1x, dan `already_claimed` di log.
  2. `@semua buru goblin` → tunjukkan `Diki` & `Dipi` menargetkan 2 goblin berbeda secara bersamaan.
  3. `@diki panen` / `@dipi ikut` → tunjukkan kontrol individual.
  4. Simulasi kegagalan (matikan 1 host atau gunakan `--provider scripted`) → tunjukkan pelepasan lock dan pengambilalihan order.
- **Ringkasan Pengujian:**
  - `343` unit & integrasi test lulus (`tests/test_companions.py` memverifikasi endpoint `/diki` & `/dipi`, guardrail 3 tool, dedupe `order_id`, lock koin/target/plot, `INFO` vs `REQUEST`, dan offline fallback).
  - Performa render panel Tab 4 terukur `p95 = 0.25 ms` (di bawah batas `5 ms/frame`).

---

## Slide 9: Limitasi Jujur Sistem
- **Koordinasi Kooperatif (Bukan Game Theory):** `Diki` dan `Dipi` bekerja sama melayani satu pemain, sehingga konflik yang terjadi adalah **kontensi sumber daya & lock**, bukan *Prisoner's Dilemma* / *Nash Equilibrium*.
- **Memori Sederhana:** Catatan agen memakai JSON FIFO sederhana (`<= 20` entri), belum menggunakan *vector database* / RAG.
- **Keamanan Jaringan Lokal:** Server MCP mengikat `127.0.0.1` untuk demo lokal tanpa lapisan autentikasi OAuth/TLS eksternal.
- **Ketergantungan Kuota API:** Mode LLM bergantung pada kuota penyedia API eksternal (dimitigasi dengan kebijakan bangun hemat kuota dan mode cadangan `SKRIP`).

