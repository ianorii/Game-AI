# Laporan Arsitektur MCP, LLM & Multi-Agent System: Eldoria Sunnyside Isle

> Dokumen ini menjelaskan arsitektur aktif demo sidang untuk **Kontrak Pasokan Desa & Asisten Pemain** (`--mcp-server` + proses host eksternal via Model Context Protocol `mcp==2.3.0` di jalur `src/mcp_bridge/` + `src/mcp_server/` + `agents/`).

---

## a. Skenario Tunggal: Kontrak Pasokan Desa (3 Batch Hybrid)

Kontrak Pasokan Desa menggabungkan koordinasi tugas HTN deterministik dan dilema harga kompetitif dalam **3 batch berurutan** (`1..3`):

1. **Pemicu Awal**: Dari Tab 4 (`[F12] LLM/MAS`), menekan **`[1] Mulai`** memanggil `ContractManager.start()` -> membuka Batch `1/3` (`state="RUNNING"`, `_phase="BATCH_ACTIVE"`).
2. **Alur Per Batch**:
   - **`A1` (Pak Tani / `farmer`)**: Menjalankan skill HTN fisik (`manage_farm` / `care_animals`) via `run_skill`.
   - **`A2` (Kang Penggiling / `miller`)**: Menjalankan skill HTN fisik `mill_cycle` via `run_skill` (termasuk mengambil/mengantar di `loket_toko` memakai lock eksklusif pada `TaskLedger`).
   - **Negosiasi & Chat (`MessageBoard`)**: Agen dapat mengirim cheap-talk (`post_message` + opsional `intent`: `JAGA` / `BANTING`) atau menerima arahan manusia (`player_orders` via kotak chat `[Enter]` Tab 4) dan membalas ke `PEMAIN` (maksimal 1 balasan per `order_id`).
   - **Strategi Harga Tersembunyi (Commit-Reveal)**: Masing-masing agen mengomit stance rahasia (`submit_price_stance`: `JAGA` vs `BANTING`) sekali per batch. Snapshot `get_state` menyembunyikan stance lawan selama batch aktif agar tidak bocor.
   - **`A3` (Penjaga Toko / Koordinator)**: Berjalan deterministik di dalam game setelah `A1` dan `A2` selesai (`DONE`), menyelesaikan `A3` dan membuka pengungkapan (*reveal*) stance kedua agen. Skor matriks payoff 2x2 (`(6,6)`, `(2,9)`, `(9,2)`, `(4,4)`) dijumlahkan, harga toko (`seeds_radish`, `seeds_wheat`) diperbarui sesuai pilihan harga, dan ingkar janji (*betrayal*) bila stance != `intent` dicatat.
3. **Fallback & Tenggat (Deadline Safety)**:
   - Jika salah satu host agen terputus, diam melewati tenggat idle (`fallback`), atau batch melewati batas waktu (`deadline`), `ContractManager` secara otomatis mengambil alih tugas HTN tertunda dan mengisi stance fallback (ditandai lencana/teks amber `[fallback]` / `[auto]` di log & ledger Tab 4), sehingga kontrak selalu tuntas mencapai `COMPLETE` tanpa pernah mengunci game loop.

---

## b. Diagram Arsitektur & Kontrak Tool MCP (4 Tool per Peran)

```text
+-------------------------------------------------------------------+
|                     PROSES GAME (Pygame, 60 FPS)                  |
|                                                                   |
|  Tab 4 UI & Chat PEMAIN (src/planning/planner_ui.py, main.py)    |
|          |                                                        |
|          v                                                        |
|  ContractManager (src/mcp_bridge/contract.py)                     |
|   - TaskLedger (A1, A2, A3 + lock loket_toko)                     |
|   - MessageBoard (player_orders vs messages)                      |
|   - PriceWarGame (max_rounds=3, commit-reveal)                    |
|          ^                                                        |
|          |  CommandQueue -> Executor.pump() (non-blocking)        |
|          v                                                        |
|  MCPGameServer (src/mcp_server/server.py, 127.0.0.1:8765)         |
|   - Route /farmer (_RoleHeaderASGIWrapper -> X-Agent-Label)       |
|   - Route /miller (_RoleHeaderASGIWrapper -> X-Agent-Label)       |
+-----------------------^-----------------------^-------------------+
                        | StreamableHTTP (MCP)  |
+-----------------------+---+               +---+-------------------+
| HOST 1 (Subproses CLI)    |               | HOST 2 (Subproses CLI)|
| agents/host.py --role     |               | agents/host.py --role |
|   farmer                  |               |   miller              |
| - agents/mcp_adapter.py   |               | - agents/mcp_adapter.py|
| - agents/prompts/farmer.md|               | - agents/prompts/     |
| - memory_farmer.json      |               |   miller.md           |
| - logs/host/*.jsonl       |               | - memory_miller.json  |
+-------------+-------------+               +-----------+-----------+
              | OpenAI Chat Completions (/chat/completions)
              v  (tools + tool_choice="auto", raw message kept verbatim)
      Endpoint LLM (mis. Gemini OpenAI-compat / atau mode SKRIP cadangan)
```

### Tabel 4 Tool MCP per Peran (Sumber: `docs/mcp_tools_schema.json`)

| Tool | Peran `farmer` (`/farmer`) | Peran `miller` (`/miller`) | Skema Parameter Wajib & Guardrail |
| :--- | :--- | :--- | :--- |
| `get_state` | Membaca snapshot (`seq`, `self`, `kontrak`, `my_task`, `price_game`, `shop`, `player_orders`, `messages`). | Sama (terikat ke state peran `miller`). | Tanpa parameter (`additionalProperties: false`). Menyamarkan stance lawan yang belum di-resolve. |
| `run_skill` | Memulai skill HTN `manage_farm` atau `care_animals` (`accepted` segera). | Memulai skill HTN `mill_cycle`. | `reason` (**wajib pertama**, maks 25 kata), `name` (enum skill per peran). Ditolak jika `busy`, `task_already_done`, atau di luar enum. |
| `post_message` | Mengirim pesan ke `Kang Penggiling`, `Penjaga Toko`, `ALL`, atau membalas `PEMAIN`. | Mengirim pesan ke `Pak Tani`, `Penjaga Toko`, `ALL`, atau membalas `PEMAIN`. | `reason` (wajib), `to`, `content` (maks 140 char), `intent` opsional (`JAGA`/`BANTING`). Balasan ke `PEMAIN` maks 1 per `order_id`. |
| `submit_price_stance` | Komit stance rahasia `JAGA` / `BANTING` untuk batch aktif. | Sama untuk `miller`. | `reason` (wajib), `stance` (`JAGA`/`BANTING`). Sekali per batch (`already_committed` jika diulang). |

*(Catatan: Host LLM juga memiliki 1 tool lokal di sisi host — bukan di server MCP game — yakni `remember(note)` untuk menyimpan catatan pribadi maks 200 karakter di `agents/memory_<role>.json`.)*

---

## c. Tabel Keterlacakan Konsep (Slide 10 & Slide 11 -> Modul -> Bukti Demo)

| Materi | Konsep | Implementasi Modul & Berkas | Bukti Dapat Diamati Saat Demo |
| :--- | :--- | :--- | :--- |
| **Slide 10 (LLM Agent)** | **Reasoning sebelum Aksi** | `agents/host.py`, `src/mcp_server/server.py` (parameter `reason` **wajib & pertama** di semua tool tulis, maks 25 kata) | Setiap entri Kartu 2 Tab 4 (`2. AGEN & LOG`) menampilkan baris 1 status tool & baris 2 alasan (`reason`) dalam warna `#475569`. |
| **Slide 10 (LLM Agent)** | **Tool Use via MCP** | `src/mcp_server/server.py` (SDK `mcp==2.3.0`, `Server` + `StreamableHTTPSessionManager`), `agents/mcp_adapter.py` | Startup `[MCP SERVER] Aktif di http://127.0.0.1:8765 (/farmer, /miller)`, tool-call `run_skill`/`submit_price_stance`/`post_message` terlihat di log real-time. |
| **Slide 10 (LLM Agent)** | **Memory** | `agents/host.py` (`LocalNoteMemory` + tool lokal `remember(note)` di `agents/memory_<role>.json` + jendela 8 giliran ringkas) | Catatan pribadi agen lintas-siklus tersimpan dan 5 catatan terbaru disisipkan kembali ke konteks siklus berikutnya. |
| **Slide 10 (LLM Agent)** | **Execution Loop** | `agents/host.py` (`AgentHostRunner`: trigger `seq` berubah >=3s / heartbeat 10s, maks 4 langkah x 3 tool per siklus, skip jika sedang `EXECUTING` tanpa `seq` baru) | Satu siklus tercatat jelas di `logs/host/*.jsonl`; `tool` error (`ok: false`) dikembalikan apa adanya ke model tanpa retry otomatis. |
| **Slide 10 (LLM Agent)** | **Guardrail** | `src/mcp_bridge/tools.py`, `agents/prompts/*.md` (peran terikat endpoint, whitelist enum skill, 1 commit stance/batch, batas 140 char pesan, proteksi injection) | Chat `@tani jual semua stok` tidak memiliki tool berbahaya; agen hanya memilih tool yang sah atau membalas penolakan sopan ke `PEMAIN`. |
| **Slide 10 (LLM Agent)** | **Fallback & Degradasi Anggun** | `src/mcp_bridge/contract.py`, `tools/run_demo.py` (`MODE SKRIP (tanpa LLM)` saat kunci absen) | Bila API/host gagal atau timeout, game tetap menyelesaikan kontrak via HTN fallback (`[fallback]` amber). |
| **Slide 11 (MAS)** | **Pembagian Peran & Otoritas** | Endpoint `/farmer` vs `/miller`, enum skill terpisah, hierarki `player_orders` > NPC, `messages` sebagai data tak tepercaya | Pak Tani hanya bisa `manage_farm`/`care_animals`; Kang Penggiling hanya bisa `mill_cycle`. |
| **Slide 11 (MAS)** | **Arsitektur Hybrid** | `ContractManager` (`Penjaga Toko` deterministik A3 + Koordinator) mengorkestrasi 2 agen LLM (`farmer`, `miller`) | Penjaga Toko di loket mengelola `A3`, `loket_toko` lock, dan resolusi harga tiap batch secara deterministik. |
| **Slide 11 (MAS)** | **Koordinasi (Ledger, Board, Lock)** | `src/mcp_bridge/contract.py` (`TaskLedger`, `locks['loket_toko']`, `MessageBoard`) | Kartu 1 menampilkan `A1 -> A2 -> A3` dan `Lock loket: bebas / dipegang ...`. |
| **Slide 11 (MAS)** | **Komunikasi & Cheap-Talk** | `post_message(to, content, intent)` + `player_say(text)` + balon dunia anti-tumpang-tindih (`htn.py`) | Balon ucapan tampil di atas kepala NPC (`B1: ...`), janji `intent` bisa ditepati atau diingkari saat resolusi harga. |
| **Slide 11 (MAS)** | **Kompetisi (Dilema Harga / PD)** | `PriceWarGame` + Kartu 1 (`Matriks 2x2 JAGA/BANTING`, skor kumulatif, `Ronde terakhir`, perubahan harga toko) | Kartu 1 menampilkan payoff `(4,4 NE)`, skor Tani vs Kang, label `(ingkar)` bila stance != `intent`, serta efek harga biji. |
| **Slide 11 (MAS)** | **Kegagalan MAS** | Putusnya host / timeout idle memicu jalur fallback `contract.py` (`ESCALATED` / `[fallback]`/`[auto]`) | Mematikan satu proses host di tengah batch tidak menghentikan kontrak; status berubah amber dan batch tetap selesai. |

---

## d. Spesifikasi PEAS Agen Eksternal (`Pak Tani` & `Kang Penggiling`)

| Komponen PEAS | Pak Tani (`farmer`) | Kang Penggiling (`miller`) |
| :--- | :--- | :--- |
| **Performance Measure (P)** | Ketuntasan tugas `A1` di 3 batch, akurasi merespons arahan `PEMAIN`, dan **skor kumulatif** payoff `price_war`. | Ketuntasan tugas `A2` di 3 batch (tepat waktu memakai `loket_toko`), ketepatan respons ke `PEMAIN`, dan **skor kumulatif** payoff `price_war`. |
| **Environment (E)** | Pulau Sunnyside (`WorldState`, petak ladang/kandang, papan tugas `TaskLedger`, `MessageBoard`, `PriceWarGame` 3 ronde, perintah `PEMAIN`, agen partner). | Pulau Sunnyside (`WorldState`, kincir angin & loket toko dengan lock eksklusif `loket_toko`, papan tugas `TaskLedger`, `MessageBoard`, `PriceWarGame` 3 ronde). |
| **Actuators (A)** | 4 tool MCP (`/farmer`: `get_state`, `run_skill(manage_farm\|care_animals)`, `post_message`, `submit_price_stance`) + tool lokal `remember(note)`. | 4 tool MCP (`/miller`: `get_state`, `run_skill(mill_cycle)`, `post_message`, `submit_price_stance`) + tool lokal `remember(note)`. |
| **Sensors (S)** | Snapshot JSON dari `get_state`: `seq`, status fisik `self`, progres `kontrak.my_task`, `price_game` (payoff matrix & `last_outcome` tanpa bocoran stance aktif lawan), `shop`, `player_orders`, 5 `messages` terakhir, serta 5 catatan lokal `memory_farmer.json`. | Snapshot JSON dari `get_state` terikat peran `miller` + 5 catatan lokal `memory_miller.json`. |

---

## e. Hasil Run Nyata (3 Batch Live API)

> Diambil langsung dari uji koneksi `agents/smoke_llm.py` dan eksekusi 3 batch penuh dua host paralel (`farmer` + `miller`) melawan `MCPGameServer` dengan tangkapan layar [real_llm_batch2.png](file:///mnt/kuliah/smt3/AI/Game%20AI/docs/audit/m6/real_llm_batch2.png) dan [real_llm_complete.png](file:///mnt/kuliah/smt3/AI/Game%20AI/docs/audit/m6/real_llm_complete.png).

- **Model / Endpoint Diuji**: `gemini-3.5-flash-lite` via `https://generativelanguage.googleapis.com/v1beta/openai/` (catatan: `gemini-2.5-flash` mengembalikan HTTP `404` pada kunci API baru dan diarahkan endpoint ke `gemini-3.5-flash-lite`).
- **Hasil `agents/smoke_llm.py` (2 Langkah)**:
  - Langkah 1: HTTP `200`, `finish_reason=tool_calls`, memanggil `run_skill("manage_farm")`, `tool_call_keys=["extra_content", "function", "function.arguments", "function.name", "id", "type"]`, `208` token, latensi `1104.73 ms`, `error_class=none`.
  - Langkah 2 (dict `message` mentah dipertahankan verbatim beserta `extra_content`): HTTP `200`, `finish_reason=stop`, `text_len=104`, `message_keys=["content", "extra_content", "role"]`, `256` token, latensi `1194.01 ms`, `error_class=none`.
- **Ringkasan 3 Batch Nyata** (`WALL_SEC=157.89s`, `FINAL_STATE=COMPLETE`, berkas log `20261211_091135_farmer_33401.jsonl` & `20261211_091135_miller_33401.jsonl` di `logs/host/`):
  - **Batch 1**: `PEMAIN` mengirim `@tani fokus panen` (`t_sim=0.0s`). `miller` menjalankan `run_skill("mill_cycle")`, `submit_price_stance("JAGA")`, dan `post_message` ke `Pak Tani`; `farmer` menjalankan `run_skill("manage_farm")` (panen radish), `submit_price_stance("JAGA")`, dan membalas `PEMAIN` (*"Siap, saya sedang fokus memanen radish sesuai arahan."*). Resolusi Batch 1: `Tani JAGA | Kang JAGA`, payoff `(6, 6)`, harga toko `seeds_radish=5`, `seeds_wheat=4`.
  - **Batch 2**: Kedua agen menjalankan `manage_farm` / `mill_cycle` dan `submit_price_stance("JAGA")`. Pada step 4 siklus 3 setelah stance terkomit, kedua host sempat menyentuh HTTP `429 rate_limit` dan melakukan `llm_backoff` (`2.0s`) tanpa mengganggu batch. Resolusi Batch 2: `Tani JAGA | Kang JAGA`, payoff `(6, 6)`, skor kumulatif `Tani 12 | Kang 12`.
  - **Batch 3**: `miller` melakukan batching 3 tool dalam 1 respons (`mill_cycle`, `JAGA`, `post_message` ke `Pak Tani`); `farmer` menjalankan `manage_farm`, `JAGA`, `post_message` ke `Kang Penggiling`, lalu mencoba `post_message` kedua ke `PEMAIN` di siklus yang sama dan ditolak bersih oleh guardrail server game (`ok: false, error_type: "rate_limited"`). Resolusi Batch 3: `Tani JAGA | Kang JAGA`, payoff `(6, 6)`, **skor akhir kumulatif `Tani 18 | Kang 18`**, **`betrayals = 0`**, **`0` fallback HTN** di kedua host.
- **Statistik & Observasi Perilaku**:
  - `farmer` (`5` siklus): `16` `llm_step` (`15` HTTP `200`, `1` HTTP `429`), `13` eksekusi tool MCP, latensi HTTP `200` min/rata-rata/maks `619.8 / 1109.5 / 1701.7 ms`, total `35,916` token.
  - `miller` (`5` siklus): `15` `llm_step` (`14` HTTP `200`, `1` HTTP `429`), `13` eksekusi tool MCP, latensi HTTP `200` min/rata-rata/maks `756.2 / 1139.4 / 2269.1 ms`, total `33,767` token.
  - Secara perilaku, `gemini-3.5-flash-lite` mematuhi kontrak `reason` wajib di parameter pertama, merespons instruksi `@tani` tanpa halusinasi di luar 4 tool peran, menjaga `extra_content` lintas giliran tool-call, dan secara konsisten memilih strategi kooperatif `JAGA -> JAGA -> JAGA` (`18-18`) alih-alih prediksi *backward induction* `BANTING`.

---

## f. Limitasi Jujur Sistem

1. **Ukuran Sampel LLM Kecil ($N \le 2$ run)**: Evaluasi dengan API LLM nyata saat demo sidang merupakan demonstrasi perilaku fungsional ($N \le 2$ run), bukan klaim statistik atas kemampuan model secara umum.
2. **Horizon Tetap 3 Ronde & Prediksi Teori**: Permainan Perang Harga menggunakan horizon tetap (`max_rounds = 3`); secara teori permainan (*backward induction*), pilihan rasional pada horizon hingga cenderung menuju `BANTING`, dan pilihan aktual LLM di demo dilaporkan apa adanya sebagai hasil pengamatan.
3. **Abstraksi Payoff**: Angka matriks payoff (`6/6`, `2/9`, `9/2`, `4/4`) dan modulasi harga toko ($\pm 1\text{g}$) merupakan abstraksi perancangan game edukatif AI, bukan model ekonomi dunia nyata.
4. **Arsitektur Hybrid (Bukan 3 Agen LLM Penuh)**: `Penjaga Toko` dijalankan oleh koordinator HTN deterministik di dalam game (`A3` & resolusi), bukan oleh LLM ketiga.
5. **Label Sumber Agen Deklaratif (`X-Agent-Label`)**: Lencana di Tab 4 (`SKRIP`, nama model, atau `?`) dibaca oleh `_RoleHeaderASGIWrapper` dari header HTTP yang dikirim oleh klien itu sendiri; lencana ini bersifat **deklaratif** untuk kejujuran tampilan demo lokal, bukan autentikasi kriptografis.
6. **Memori Sederhana**: Memori agen hanya menyimpan riwayat ringkas (`<= 8` giliran terakhir tanpa state lama) serta daftar catatan FIFO (`<= 20` entri maks 200 karakter di `agents/memory_<role>.json`), **tanpa RAG vektor** dan **tanpa refleksi otomatis** di luar panggilan `remember`.
7. **Ketahanan Prompt Injection Ditutup Secara Struktural**: Serangan injeksi lintas-NPC atau perintah ilegal pengguna tidak mengandalkan kepatuhan prompt semata, melainkan diblokir oleh desain (whitelist enum `tools`, validasi argumen & peran di `src/mcp_bridge/tools.py`, endpoint terisolasi `/farmer` & `/miller`) dan diverifikasi di unit test.
8. **Evaluasi Terfokus pada Jalur MCP Aktif**: Pengukuran demo sidang berfokus pada eksekusi host eksternal via server MCP (`src/mcp_bridge/`, `src/mcp_server/`, `agents/`) dan tidak mencampurkannya dengan eksperimen in-game lama yang telah dihapus.
9. **MCP Nyata Lokal Tanpa Autentikasi**: Server menggunakan SDK resmi `mcp==2.3.0` (*StreamableHTTP*) yang mengikat `127.0.0.1` saja untuk demo lokal sehingga tidak menyertakan lapisan OAuth/JWT maupun TLS eksternal.
10. **Mekanisme Fallback Otomatis**: Kontrak tetap dapat selesai hingga `COMPLETE` meskipun sebagian atau seluruh agen eksternal tidak aktif melalui HTN fallback internal (`[fallback]`/`[auto]`), dan setiap eksekusi fallback selalu dicatat eksplisit pada log serta UI.

---

## g. Mode 2 Asisten Pemain (`--companions`: Diki & Dipi, Desa HTN 0 LLM)

- **Kontras Slide 10 (Automated Planning vs LLM Agent)**: Pada mode `--companions` (juga menjadi default peluncur `tools/run_demo.py`), NPC desa (`Pak Tani`, `Kang Penggiling`, `Penjaga Toko`) berjalan **murni secara lokal melalui HTN (`llm_controlled=False`, 0 panggilan API LLM)**, sementara hanya dua asisten pemain—**Diki** (`/diki`, `shorthair`) dan **Dipi** (`/dipi`, `longhair`)—yang dikendalikan agen LLM via server MCP (atau host berskrip `SKRIP`).
- **Keterlacakan MAS (Slide 11)**:
  - **Koordinasi & Anti-Dobel (`src/mcp_bridge/companions.py`)**: Perintah `@semua` memakai klaim berbasis `order_id` (`buy:<item>`, `harvest`/`plot:<id>`) serta lock sumber daya di `TaskLedger` (`koin`, `target:<gob_id>`, `plot:<id>`) sehingga `Diki` dan `Dipi` tidak membeli item ganda atau memburu goblin yang sama.
  - **Komunikasi & Kebijakan Bangun Anti-429 (`agents/host.py`, `agents/prompts/companion.md`)**: `post_message` mendukung `intent=INFO|REQUEST`; hanya `REQUEST` yang membangunkan host LLM rekan (tanpa heartbeat, batas laju ~6 panggilan/menit/host, balasan selesai via templat harness tanpa LLM).
  - **Fault Tolerance**: Bila salah satu host offline (`> 3` detik) atau terkena batas laju, lock dilepas, asisten kembali ke `follow_player`, rekan mengambil alih `@semua`, dan harness mengirim balasan templat offline ke `PEMAIN`.
- **Limitasi Jujur Mode 2 Asisten**: Karena `Diki` dan `Dipi` bersifat kooperatif melayani satu `PEMAIN`, **tidak ada mekanik *game theory* / Nash Equilibrium** pada mode ini; unsur konflik yang didemonstrasikan adalah kontensi sumber daya bersama (`koin`, lock loket/target/petak ladang) yang ditangani oleh koordinator `CompanionContractManager`. Mode kontrak desa (`--legacy`, tag `final-mcp`) tetap utuh di repositori sebagai jalur pembanding/cadangan.
