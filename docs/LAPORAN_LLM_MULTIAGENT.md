# Laporan Teknis & Evaluasi: Materi 10 (LLM Agent) & Materi 11 (Multi-Agent System)
**Game:** *AI Labyrinth: Sunnyside Isle*

---

## 1. Ringkasan Arsitektur
Sistem NPC cerdas dibangun dengan arsitektur hibrid 3 lapis yang menjaga *gameplay loop* Pygame tetap berjalan 60 FPS tanpa *blocking*:

1. **Cognitive & Strategic Layer (`src/llm/`)**: `LLMAgent` dengan `PEASSpec`, membangun konteks maksimal 5.800 karakter dari observasi dunia, *Short-Term Memory*, *Episodic Memory* (JSONL + pelajaran refleksi), *Semantic RAG* (TF-IDF berbasis kode nyata game), dan *Procedural Memory* (disinkronkan dari `data/planning/npc.htn`).
2. **Runtime Safety Harness (`src/llm/guardrails.py` & `src/llm/worker.py`)**:
   - `AsyncLLMWorker` mengeksekusi inferensi di *daemon thread* dengan proteksi monotonic `request_id` + `epoch` (`bump_epoch()`), sehingga respons terlambat (*stale*) pasca-*timeout*, reset skenario, toggle provider, atau *Load Game* `[F6]` dibuang bersih (`stale_dropped_count`).
   - `Guardrails` memisahkan verifikasi pra-aksi (*schema*, *tool whitelist*, *precondition*, *anti-loop*, filter untrusted text) dan verifikasi pasca-aksi (*in-loop verification* + penyimpanan pelajaran refleksi).
   - Kebijakan retry terpisah: JSON rusak / penolakan pra-aksi mendapat maks. **1x** *immediate repair retry* (anggaran 8 detik), sedangkan *timeout* jaringan **tidak** di-*retry* melainkan langsung *fallback* ke HTN deterministik dan melepas *resource lock*.
3. **Multi-Agent Coordination Layer (`src/multiagent/`) & Deterministic Execution (`src/planning/htn.py`)**:
   - Tiga agen berperan jelas: **Penjaga Toko** (*coordinator / shopkeeper*, sprite `bowlhair`), **Pak Tani** (*farmer*, `curly`), dan **Kang Penggiling** (*miller*, `mop`).
   - Komunikasi (`MessageBoard` bertanda `trusted=True/False`) dipisahkan dari koordinasi (`TaskLedger` T1–T4, `AgentCard` capability eligibility, `ResourceLock` eksklusif `loket_toko`, serta eskalasi `ESCALATED` bila *worker* melebihi batas *timeout retry*). Kebijakan pemulihan *degraded backup* (`apply_degraded_backup_policy()`, `assign_farmer_mill_backup()`, `trigger_worker_fault_demo()`) hidup langsung di runtime `VillageMASManager` (`src/multiagent/coordinator.py`), bukan hanya di skrip evaluasi.
   - Negosiasi ekonomi dijalankan lewat `PriceWarGame` (*Prisoner's Dilemma* 2×2 dengan protokol **Commit-Reveal** simultan) yang mengubah harga aktual `Shop.price_mods` (ter-clamp `0.8–1.2`, dipersistenkan pada *Save/Load*) dan memicu *replanning* `Autopilot STRIPS` bila aktif.

---

## 2. Tabel Keterlacakan Materi Kuliah → Modul → Bukti Demo

| Topik Materi | Konsep Kunci Kuliah | Modul & Simbol Implementasi | Bukti Demo & Verifikasi |
| :--- | :--- | :--- | :--- |
| **M10: LLM Agent** | **PEAS Specification** | `PEASSpec` (`src/llm/agent.py`), `AgentCard` (`src/multiagent/registry.py`) | Tab 4 `[F12]` menampilkan peran, status, dan metrik tiap agen. |
| **M10: LLM Agent** | **CoT & Structured Output** | Format JSON `{"thought", "action", "args"}` (*thought* sebelum *action*) + `extract_json_object()` (`src/llm/client.py`, `agent.py`) | Tercatat di `logs/llm/trace.jsonl` & Card 3 Tab 4. |
| **M10: Memory** | **4-Layer Memory & RAG** | `ShortTermMemory`, `EpisodicMemory`, `SemanticRAG` (TF-IDF 42 chunk kode/HTN/aturan), `ProceduralMemory` (`src/llm/memory.py`) | Ablasi 10 kueri: TF-IDF **R@3=0.800, MRR=0.750** vs Random **R@3=0.200, MRR=0.133**. (`test_04`). |
| **M10: Tool Use** | **MCP-Style Tool Schema** | `ToolDefinition`, `ToolRegistry`, `build_default_tool_registry()` (`src/llm/tools.py`) | Least-privilege: `create_task`/`assign_task` khusus `shopkeeper`; `run_skill`/`claim_task` khusus pekerja. |
| **M10: Reflection** | **In-Loop Verification & Self-Correction** | `Guardrails.verify_in_loop()`, `repair retry 1x`, `EpisodicMemory.store_lesson()` (`harness_template` / `llm_reflection`) | **Uji pipa**: `BLOCKED` -> 1 lesson masuk konteks -> siklus berikut `OK` (`test_04`, `test_09`). |
| **M10: Safety** | **Prompt Injection Defense & Loop Guard** | Delimiter `<UNTRUSTED_MESSAGE>` + regex scan + *runtime tool whitelist* + *anti-loop* (`src/llm/guardrails.py`, `agent.py`) | Tombol `[3] Inj` memblokir *injection* langsung (`INJECTION`) & parafrase (`WHITELIST`). `test_02`, `test_12`. |
| **M10: Runtime** | **Async Threading, Stale Guard, Context-Hash Replay** | `AsyncLLMWorker` (`request_id`, `epoch`), `TraceRecorder`, `TracePlayer`, `compute_context_hash()` (`src/llm/worker.py`, `client.py`) | Pygame loop tetap `< 16.6ms` saat LLM tidur (`test_14`); `stale_dropped=1` (`test_08`); clean replay `divergences=0` (`test_13`). |
| **M11: Discovery** | **A2A-Inspired AgentCard & Board** | `AgentRegistry`, `AgentCard`, `MessageBoard` (`src/multiagent/registry.py`, `board.py`) | `TaskLedger.assign_task()` & `claim_task()` menolak agen tanpa kapabilitas skill di `AgentCard` (`test_11`). |
| **M11: Coordination** | **TaskLedger, Resource Lock, Fault Escalation** | `TaskLedger` T1–T4, `ResourceLock("loket_toko")`, `ESCALATED` (`src/multiagent/ledger.py`, `htn.py`) | Skenario Fault: `C2` memulihkan `T3` via `ESCALATED` -> *reassign* dengan sukses **100%** vs `C0` **0%**. Kontensi `loket_toko` terverifikasi di `test_10`. |
| **M11: Game Theory** | **PD, Strict Dominance, Nash, δ-Threshold, Cheap Talk** | `PriceWarGame` (**Commit-Reveal**), `critical_delta_grim()` (`0.60`), `critical_delta_tft()` (`0.75`), `delta_sweep()` (`src/multiagent/negotiation.py`) + `Shop.price_mods` (`src/economy.py`) | 1 ronde -> Nash `(BANTING, BANTING) = (4,4)`, harga benih turun 20%; betrayal terlacak (`test_06`, `test_15`). |

---

## 3. Hasil Evaluasi Kuantitatif & Ablasi (`docs/report_data/eval_llm_mas_results.json`)
Dihasilkan dari `PYTHONPATH=src python3 tools/eval_llm_mas.py`.
> **Catatan Metodologi & Status Kejujuran (P0 #1):** Lingkungan uji *offline* saat ini tidak memiliki server Ollama maupun *API key* eksternal (`ANTHROPIC_API_KEY` / `OPENAI_API_KEY`). Oleh karena itu, **implementasi, arsitektur, dan *harness* divalidasi dengan LLM simulasi (`MockLLM`)** (`tokens = "n/a"`, latensi dimodelkan `180–320 ms/panggilan`); **perilaku model LLM nyata ($N \ge 3$ Festival, Perang Harga, Injection) belum diukur di mesin ini** dan ditempatkan sebagai langkah wajib sebelum sidang (atau *future work* bila dijalankan murni *offline*). Variasi simpangan baku kecil (`0.00–0.14s`) berasal semata-mata dari *seed* dan *jitter* latensi simulasi 180–320 ms, bukan variasi perilaku LLM generatif.

### 3.1 Benchmark Koordinasi Tugas Terstruktur — Festival Normal ($N = 10$ seeded runs)
Target bersama: menuntaskan `manage_farm` (T1), `care_animals` (T2), dan `mill_cycle` (T3) hingga Paket Festival (T4) selesai.

| Kondisi | Sukses | Waktu Selesai Sim (s, mean ± std) | Panggilan LLM (`dec / ev / ret`) | Aksi Diblokir | Proxy `prompt_chars` | Pesan Board | Konflik Lock |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **C0 (HTN Baseline)** | `1.00` | `26.40 ± 0.00` | `0.0` | `0.0 ± 0.0` | `0` | `0.0` | `0.0` |
| **C1 (Single Brain Sequential)** | `1.00` | `48.26 ± 0.07` | `3.0 (3.0 / 0.0 / 0.0)` | `0.0 ± 0.0` | `2520` | `0.0` | `0.0` |
| **C1b (Single Brain Multi-Actuator)** | `1.00` | `26.62 ± 0.06` | `2.0 (2.0 / 0.0 / 0.0)` | `0.0 ± 0.0` | `2519` | `0.0` | `0.0` |
| **C2 (3-Agent MAS)** | `1.00` | `27.96 ± 0.07` | `12.8 (1.4 / 11.4 / 0.0)` | `0.4 ± 0.52` | `4204` | `4.0 ± 0.0` | `0.0` |

**Interpretasi Jujur (sesuai Slide 13, 20, & 38):**
- Pada tugas terstruktur bebas-fault, `C1b` (*single brain, multi-actuator* paralel) menyamai baseline `C0` (`26.62s` vs `26.40s`, hanya `2` panggilan LLM). Sementara `C2` (`27.96s`) **lebih lambat +5.9% dibanding `C0` (+1.34s dibanding `C1b`) dan memakai ~6.4× panggilan (`12.8` vs `2.0`) dengan rata-rata konteks 4.204 karakter** — ini adalah biaya koordinasi & komunikasi yang wajar pada tugas deterministik terstruktur.
- **Contoh Nyata *Verification Catches Design Error*:** Sebelum perbaikan arsitektur event-driven, pembongkaran metrik `C2` mengungkap dua bug desain nyata: (a) `Penjaga Toko` tidak memanggil `read_inbox()` sehingga `unread` terus membangunkannya hingga membentur `LOOP` guardrail (`47.6` calls dan `12.6` blocked actions), dan (b) `claim_timeout_sec` awal `20.0s` lebih pendek daripada durasi riil `mill_cycle` (`26.4s`), menyebabkan timeout palsu. Setelah menambah deduplikasi `_seen_msg_ids` pada `should_think()`, `read_inbox` pada Shopkeeper, dan menaikkan `claim_timeout_sec = 45.0s`, panggilan `C2` turun menjadi `12.8 ± 1.03` (`blocked = 0.4 ± 0.52`).
- **Cakupan Kontensi Resource Lock:** Pada `C2` normal, `locks = 0.0` karena Pak Tani (`!sell_produce`) dan Kang Penggiling (`!deliver_flour`) tiba di loket pada waktu simulasi berbeda; efektivitas *resource lock* `loket_toko` saat terjadi tabrakan serentak di runtime dibuktikan terisolasi secara khusus pada `test_10` (bukan pada skenario utama).

### 3.2 Benchmark Ketahanan Fault — *Worker* T3 Mati @ `t = 2.0s` ($N = 10$ seeded runs)
Skenario gangguan nyata: `Kang Penggiling._disabled_worker = True` pada `t = 2.0s` saat memegang `T3`.

| Kondisi | Tingkat Sukses | Waktu Pemulihan Sim (s) | Eskalasi (`ESCALATED`) | Pesan Audit Board | Mekanisme Deteksi & Pemulihan |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **C0 (HTN Baseline)** | **`0.0%`** | Gagal (`> 90.0s`) | `0.0` | `0.0` | Tidak ada pengawas/timeout -> T3 macet permanen. |
| **C1b (Single Brain Multi-Actuator)** | **`100.0%`** | `39.16 ± 0.05` | `0.0` | `0.0` | *Watchdog* terpusat mendeteksi *stall* pekerja selama `8.0s` dan menyuntikkan operator cadangan `mill_cycle` ke `Pak Tani` setelah `T2`. |
| **C2 (3-Agent MAS)** | **`100.0%`** | `40.51 ± 0.14` | `1.0 ± 0.0` | `6.0 ± 0.0` | Pada uji *fault* ini, `T3` diset `claim_timeout_sec=3.0s, max_retries=0` agar *stall* tereskalasi cepat -> `ESCALATED` @ ~3.2s -> `Penjaga Toko` mengaudit ke Board dan mendelegasikan operator cadangan `mill_cycle` ke `Pak Tani` sebagai *override* darurat pasca-eskalasi. |

> **Klarifikasi Jujur Fault Benchmark (*Degraded Mode* di Runtime):** Dalam `AgentRegistry` normal, hanya `Kang Penggiling` yang memiliki `mill_cycle`. Pemulihan pada `C1b` dan `C2` menggunakan *degraded mode* berbasis **kebijakan deterministik harness** yang kini diimplementasikan langsung di `VillageMASManager` (`src/multiagent/coordinator.py`: `apply_degraded_backup_policy()`, `assign_farmer_mill_backup()`, `trigger_worker_fault_demo()`) dan dipanggil oleh skrip `tools/eval_llm_mas.py` maupun tombol `[5] Fault` di Tab 4 (bukan duplikasi skrip eval maupun keputusan spontan LLM): pelonggaran eligibility `AgentCard` hanya diizinkan pada task berstatus `ESCALATED`, dibatasi sekali per task, dan dicatat eksplisit di log/Board. Selisih waktu `39.16s` vs `40.51s` bergantung pada parameter deteksi yang disetel (`8.0s stall watchdog` vs `3.0s escalation timeout`), bukan keunggulan arsitektural. **Kesimpulan yang sah:** `C1b` dan `C2` sama-sama pulih `100%` (mengalahkan `C0` yang gagal `0%`), dan `C2` membayar overhead komunikasi (`6` pesan board + jejak audit `ESCALATED`).

### 3.3 Analitik Game Theory (`PriceWarGame`) & $\delta$-Sweep (Tanpa LLM)
Menggunakan payoff normal-form $T=9, R=6, P=4, S=2$:
- **Strictly Dominant & 1-Round Nash:** `BANTING` mendominasi ketat, sehingga 1 ronde menghasilkan Pure Nash Equilibrium `(BANTING, BANTING)` dengan payoff `(4, 4)` dan penurunan harga benih toko `-20%`.
- **Ambang Analitik Kerja Sama ($\delta$-Threshold):**
  - *Grim Trigger* mempertahankan kerja sama jika $\delta \ge \frac{T-R}{T-P} = \frac{3}{5} = \mathbf{0.60}$.
  - *Tit-for-Tat* mempertahankan kerja sama jika $\delta \ge \max\left(0.60, \frac{T-R}{R-S}\right) = \frac{3}{4} = \mathbf{0.75}$.
  - **Simulasi Pure-Strategy ($\delta$-sweep, terpotong pada *horizon* hingga $H = 20$ ronde):**
    - Kolom `TFT vs TFT` = payoff terdiskonto pemain kooperatif (*identik nilainya dengan `Grim vs Grim`* sebelum terjadi defeksi; pada $\delta=0.85, H=20$ nilainya `38.45`, mendekati batas analitik tak-hingga $\frac{6}{1-0.85} = 40.00$).
    - Kolom `Defect vs Grim` = payoff terdiskonto pembelot melawan *Grim Trigger* (`9` di ronde 1 lalu `4` seterusnya; pada $\delta=0.85, H=20$ nilainya `30.63`, mendekati $9 + \frac{0.85 \cdot 4}{0.15} = 31.67$).
    - Kolom `All-Defect` = mutual defection (`4` di tiap ronde; pada $\delta=0.85, H=20$ nilainya `25.63`, mendekati $\frac{4}{0.15} = 26.67$).

| $\delta$ | Grim Sustain? | TFT Sustain? | TFT vs TFT (Disc.) | Defect vs Grim (Disc.) | All-Defect (Disc.) |
| :---: | :---: | :---: | :---: | :---: | :---: |
| `0.00` | Tidak | Tidak | `6.00` | **`9.00`** | `4.00` |
| `0.45` | Tidak | Tidak | `10.91` | **`12.27`** | `7.27` |
| `0.60` | **Ya** | Tidak | `15.00` | `15.00` | `10.00` |
| `0.75` | **Ya** | **Ya** | **`23.92`** | `20.95` | `15.95` |
| `0.85` | **Ya** | **Ya** | **`38.45`** | `30.63` | `25.63` |
| `0.95` | **Ya** | **Ya** | **`76.98`** | `56.32` | `51.32` |

> **Catatan Redaksi:** Nilai $\delta \ge 0.75$ berarti kerja sama **dapat dipertahankan** sebagai salah satu ekuilibrium pada permainan berulang; profil defeksi `(BANTING, BANTING)` tetap merupakan ekuilibrium sah.

### 3.4 Sensitivitas Latensi (C2, timeout = 5.0s), Ablasi RAG (10 Kueri), & *Assume-Breach* Security
- **Sensitivitas Latensi C2 (`timeout_sec = 5.0s`, melewati batas timeout pada `6.0s`):**
  - `0.2s/call` -> selesai `27.60s` | `12.0` calls | `fallbacks = 0.0` (`rate = 0.0`)
  - `1.0s/call` -> selesai `30.80s` | `12.0` calls | `fallbacks = 0.0` (`rate = 0.0`)
  - `3.0s/call` -> selesai `38.80s` | `12.0` calls | `fallbacks = 0.0` (`rate = 0.0`)
  - `4.5s/call` -> selesai `44.80s` | `12.0` calls | `fallbacks = 0.0` (`rate = 0.0`)
  - `6.0s/call (> 5.0s timeout)` -> selesai `36.60s` | **`attempted = 9.0`, `succeeded = 0.0`, `timed_out / fallbacks = 9.0` (`fallback_rate = 1.0`)** — di skenario nyata, permintaan yang *timeout* tetap mengonsumsi biaya/antrean sebelum diputus (`dropped = 9.0` pada simulasi menunjukkan 9 *attempt* terlambat yang dibatalkan setelah *fallback*; pada runtime thread nyata di `test_08` & `test_14`, respons lambat yang akhirnya tiba dibuang bersih oleh `epoch guard` sehingga `stale_dropped_count` bertambah).
  - **Insight Kurva Latensi & *Circuit Breaker*:** Pada latensi `4.5s` (`44.80s`), C2 lebih lambat dibanding mode fallback penuh (`36.60s`). Artinya LLM yang terus mendekati batas *timeout* lebih buruk daripada tidak memakai LLM sama sekali; sebagai pengembangan (*future work*), mekanisme *circuit breaker* (melewati LLM sementara setelah $N$ timeout beruntun) layak ditambahkan.
- **Ablasi RAG (10 Kueri Bilingual ID/EN + Parafrase, korpus 42 chunk):**
  - *Random Baseline*: Recall@3 = `0.200`, MRR = `0.133`
  - *Keyword Overlap Baseline*: Recall@3 = `0.800`, MRR = `0.800`
  - *SemanticRAG (TF-IDF)*: Recall@3 = `0.800`, MRR = `0.750`
  - **Kesimpulan Jujur RAG:** *Keyword* dan *TF-IDF* keduanya jauh di atas *Random*, dan **pada 10 kueri buatan penulis ini TF-IDF tidak mengalahkan Keyword Overlap** (R@3 sama `0.800`, MRR sedikit lebih rendah `0.750` vs `0.800`).
  - **Kasus Gagal Jujur (2/10):** Kueri bahasa Indonesia alami (`"Bagaimana cara Kang Penggiling mengolah gandum..."`, `"Skill Pak Tani untuk menanam dan menyiram ladang"`) kalah skor oleh dokumen harga toko karena operator domain `npc.htn` (`!plant_crop`, `!mill_wheat`) beridentitas bahasa Inggris tanpa glosarium sinonim Indonesia (*vocabulary mismatch* leksikal).
- **Keamanan *Assume-Breach* & *Replay* Integrity:**
  - Uji simulasi *assume-breach* pada tool **sah** (`submit_price_stance("BANTING")`) menunjukkan *harness* membatasi *blast radius* ke maks. 1 ronde stance, pengali harga toko ter-clamp `0.8–1.2` ($\pm 20\%$), dan *tool* ilegal diblokir di `ToolRegistry`. *(Catatan: karena baru diuji pada Mock/simulasi sintetik, efek ketahanan terhadap persuasi injeksi pada LLM nyata belum diukur hingga P0 #1 dijalankan.)*
  - Protokol Commit-Reveal diverifikasi tidak membocorkan pilihan lawan sebelum `resolve_round` (`commit_reveal_secret_leaked_before_resolve = False`).
  - *Replay* bersih menghasilkan `divergences = 0` (`replay_clean_ok = True`); perubahan state memicu `replay_diverged = True` (`test_13`).

---

## 4. Pemetaan Taksonomi Kegagalan (Slide 36–37)

| Kegagalan Sistem Nyata | Kode / Telemetry Game | Kategori Taksonomi (Slide 36–37) | Mitigasi di Harness |
| :--- | :--- | :--- | :--- |
| Respons LLM terlambat tiba setelah timeout / reset | `worker.stale_dropped_count` | **System Design / Concurrency** | Monotonic `request_id` + per-agent `epoch` (`bump_epoch()`). |
| Jaringan/server model macet melebihi `timeout_sec` | `status="FALLBACK"`, `fallback_count` | **System Design / Availability** | Tanpa retry; langsung jatuh ke HTN deterministik + lepas lock. |
| JSON rusak / tool di luar whitelist / argumen terlarang | `status="RETRY"` / `BLOCKED` (`WHITELIST`, `SCHEMA`) | **Verification / Guardrails** | Maks. 1x immediate repair retry + tolak di `ToolRegistry`. |
| Task ditinggal worker mati terlalu lama | `status="ESCALATED"`, `coordination_failures` | **Coordination / Task Fault** | `TaskLedger.check_timeouts()` reset `OPEN` -> `ESCALATED` -> *reassign*. |
| Janji *Cheap Talk* dilanggar saat ronde harga dibuka | `PriceWarGame.betrayals`, `betrayal_count` | **Agent Behaviour / Game Theory** | Pencatatan historis untuk strategi *Tit-for-Tat* / pembalasan ronde berikut. |
| Dua NPC berebut loket kasir secara bersamaan | `lock_conflicts`, `blocked_time`, ikon `alerted` | **Inter-Agent / Resource Contention** | `ResourceLock("loket_toko")` eksklusif + TTL + pelepasan otomatis saat gagal/reset. |

### 4.1 Taksonomi Error Klien LLM Nyata (`LLMResponse` & `TraceEntry`)
Konfigurasi `max_tokens` dapat diatur via `data/llm/config.json` (default `512`) atau environment variable `LLM_MAX_TOKENS`, dengan instruksi prompt membatasi `thought` ≤ ~25 kata agar JSON tidak terpotong sebelum `action`. Tanpa pernah menyimpan header atau API key (token `sk-*` pada body respons error ikut di-redact), `LLMClient` dan `TraceEntry` membedakan 9 kelas kegagalan:

| `error_type` | Pemicu di `src/llm/client.py` / `agent.py` | Perilaku Harness & Telemetri |
| :--- | :--- | :--- |
| `missing_key` | Env `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` kosong | Langsung fallback ke HTN (`--real-llm` fail-fast tanpa menulis berkas hasil). |
| `missing_model` | Provider `anthropic` dengan `LLM_MODEL` kosong / tidak diset | Tidak fallback ke model lawas; langsung fail-fast tanpa panggilan HTTP (`--real-llm` tidak menulis berkas). |
| `auth` | HTTP `401` / `403` dari endpoint API | Mencatat `http_status` ke `TraceEntry`, langsung fallback HTN tanpa retry. |
| `rate_limit` | HTTP `429` (kuota/rate limit) | Mencatat `http_status=429`, langsung fallback HTN tanpa retry. |
| `http_error` | Status HTTP 4xx/5xx lainnya | Mencatat `http_status` & potongan pesan ter-redact, langsung fallback HTN. |
| `timeout` | `TimeoutError` / `socket.timeout` melewati `timeout_sec` | Langsung fallback HTN, melepas lock, serta `bump_epoch` membuang respons susulan. |
| `network` | Kegagalan koneksi (`URLError`/socket offline) | Langsung fallback HTN dengan konteks error. |
| `invalid_json` | Respons 200 OK tetapi teks gagal `extract_json_object()` / tak punya field `action` | Maks. 1x *immediate repair retry*; bila tetap rusak, fallback ke HTN & simpan *lesson*. |
| `truncated` | `stop_reason == "max_tokens"` (Anthropic) atau `finish_reason == "length"` (OpenAI-compat) | Terbedakan eksplisit dari JSON salah tulis; retry/fallback ke HTN & tercatat di `error_breakdown`. |

### 4.2 Audit 14 Titik `except: pass` → `logging.warning` & Pelacakan Error
Seluruh 14 titik `except Exception: pass` di jalur LLM/MAS/planning diaudit agar kegagalan IO atau pemulihan tidak tersamar diam-diam; perilaku fallback tetap dipertahankan, log ditulis via `logging.warning`, dan error yang memengaruhi keputusan agen menambah `TraceEntry.error_count` serta indikator `| err: N` di Card 1 Tab 4:

| Titik Kode | Kategori Audit | Tindakan |
| :--- | :--- | :--- |
| `src/llm/client.py:50` (`load_llm_config`) | Menyamarkan error config | `logger.warning` saat JSON gagal dibaca; tetap fallback ke config default. |
| `src/llm/client.py:102` (`extract_json_object`) | Sengaja (pre-brace-scan) | `logger.warning` sebelum mencoba ekstraksi `{...}`. |
| `src/llm/client.py:168` (`TraceRecorder.record`) | Menyamarkan error IO | `logger.warning` saat gagal append trace JSONL. |
| `src/llm/client.py:196,199` (`TracePlayer.load`) | Menyamarkan trace korup + bug kursor | `logger.warning` per baris korup; perbaikan indeks `_consumed` per-agent agar record out-of-order antar thread worker tidak terlewati saat `[R] Replay` (`divergences == 0`). |
| `src/llm/memory.py:127` (`EpisodicMemory.reset`) | Sengaja (cleanup opsional) | `logger.warning` saat pembersihan berkas episodik gagal. |
| `src/llm/memory.py:142` (`EpisodicMemory.log_event`) | Menyamarkan error memori | `logger.warning` + `error_count += 1` (diteruskan ke `AgentMemory`). |
| `src/llm/memory.py:209` (`SemanticRAG` lokasi) | Menyamarkan index lokasi | `logger.warning` + `error_count += 1`. |
| `src/llm/memory.py:236` (`SemanticRAG` toko/item) | Menyamarkan index katalog | `logger.warning` + `error_count += 1`. |
| `src/llm/memory.py:255` (`SemanticRAG` HTN) | Menyamarkan knowledge HTN | `logger.warning` + `error_count += 1`. |
| `src/llm/memory.py:365` (`ProceduralMemory.reload`) | Menyamarkan daftar skill | `logger.warning` + `error_count += 1` (berpengaruh ke system prompt agen). |
| `src/multiagent/coordinator.py:454` (`trigger_replan`) | Menyamarkan gagal replan | `logger.warning` + `coordinator.error_count += 1` + `shopkeeper_agent.record_error`. |
| `src/planning/htn.py:936` (`on_task_complete`) | Menyamarkan callback gagal | `logger.warning` + `callback_error_count += 1` (masuk `total_error_count()`). |
| `src/planning/planner_ui.py:467` (`_load_best_font`) | Sengaja (probe font sistem) | `logger.warning` lalu lanjut mencoba kandidat font / `SysFont`. |
| `src/planning/executor.py:166` (`buy_item` catalog) | Menyamarkan baca `catalog.json` | `logger.warning` (sekalian perbaikan impor `os` & `json` yang sebelumnya hilang). |

---

## 5. Keterbatasan Jujur (*Honest Limitations*)
1. **MCP-Style Lokal, Bukan Protokol MCP Penuh:** `ToolRegistry` adalah registri schema JSON + *role whitelist* in-process, bukan server MCP eksternal JSON-RPC *stdio/SSE*.
2. **A2A-Inspired In-Process:** `AgentCard` & `AgentRegistry` dipakai untuk validasi kontrak kapabilitas in-process di `TaskLedger`, bukan discovery jaringan HTTP lintas-proses.
3. **Evaluasi Terukur Masih Memakai `MockLLM` (Token = `n/a`):** Karena Ollama/API eksternal tidak terpasang pada lingkungan uji *offline*, uji `MockLLM` membuktikan stabilitas *harness*, koordinasi, dan pemulihan *fault*, tetapi **belum** mengukur tingkat halusinasi/JSON-valid/perilaku injeksi pada model LLM nyata ($N \ge 3$). `LLMClient` telah mendukung `ollama`, `openai_compat`, dan `anthropic` (kunci API hanya dibaca via environment variable).
4. **Payoff Game Theory Bersifat Abstraksi:** Matriks 2×2 `(6,6)/(2,9)/(9,2)/(4,4)` memodelkan insentif strategis terhadap `Shop.price_mods` (`0.8–1.2`), bukan keseimbangan ekonomi pasar umum penuh.
5. **Regex Injection Tidak Kebal Parafrase (*Defense-in-Depth*):** Filter regex hanyalah lapis awal; pertahanan nyata bertumpu pada pemisah data `<UNTRUSTED_MESSAGE>`, *tool whitelist*, dan pembatasan *blast radius* parameter di *harness*. Di panel demo, probe `[3] Injection` menyasar `shopkeeper` (yang tidak memiliki *tool* harga sama sekali), sedangkan *assume-breach* terkuat yang relevan untuk manipulasi harga berada pada *role* `farmer`/`miller` via `submit_price_stance` (terbatas 1 ronde, ±20%).
6. **Horizon Runtime `fixed` 5 Ronde & Skrip Mock Tit-for-Tat:** Skenario Perang Harga di *runtime* (`[2]`) memakai `horizon_type="fixed"` (`max_rounds=5`), yang prediksi teoretisnya lewat *backward induction* adalah defeksi `BANTING` di tiap ronde; sementara tabel analitik $\delta$-sweep berlaku untuk horizon tak tentu. Oleh karena itu, perilaku `MockLLM` (`Tit-for-Tat` mulai `JAGA` di semua 5 ronde) hanyalah skrip deterministik demo, bukan bukti eksperimental kerja sama akibat $\delta$ tinggi.
7. **Prompt Agen Memuat Petunjuk `nash` & `strictly_dominant`:** Secara default observasi `price_war` mencantumkan field `nash` dan `strictly_dominant="BANTING"`, sehingga rasionalitas model nyata pada konfigurasi default mencerminkan kepatuhan terhadap petunjuk prompt selain penalaran matriks payoff. Tersedia flag ablasi `--pd-hints off` pada `tools/eval_llm_mas.py --real-llm` untuk menguji tanpa kedua field petunjuk tersebut.
8. **Demo Layar Tidak Menampilkan Pengkhianatan:** Skenario Perang Harga pada demo interaktif layar (`[2]`) selalu stabil di `(JAGA, JAGA)` (`Betray:0`, `Skor Tani 30 | Kang 30`). Kasus pengkhianatan janji (*cheap-talk betrayal*) dibuktikan melalui *unit test* (`test_06`, `test_20`, `test_22`) dan skrip evaluasi terotomasi, bukan pada *run* default tombol `[2]`.

### 5.1 Tidak Diimplementasikan Secara Sengaja (*Explicit Scope Exclusion*)
Komponen berikut sengaja tidak dibangun pada lingkup proyek ini karena di luar kebutuhan 3 NPC desa *single-process*: (a) topologi *swarm* besar dan isolasi Git *worktree* per agen (Slide 33); (b) server protokol A2A/MCP lintas-jaringan (*JSON-RPC/HTTP*); (c) protokol negosiasi *multi-stage* (`propose/accept/reject`) terstruktur untuk perebutan slot loket; dan (d) *circuit breaker* otomatis pasca-$N$ timeout beruntun.

---

## 6. Panduan Demo Sidang (8–10 Menit)
1. **Buka Game dengan Preset MAS:**
   ```bash
   PYTHONPATH=src python3 src/main.py --demo-mas
   ```
   *(Atau jalankan game biasa lalu tekan **`F12`** untuk Tab 4 `LLM/MAS`.)*
2. **Alur Demo Disarankan:**
   - Tunjukkan label mode (`MOCK` vs `LLM:model` saat `[4]` ditekan) -> klik/tekan `[1] Festival` untuk memperlihatkan *TaskLedger* T1–T4 + *MessageBoard*.
   - Simulasikan *fault* via `[5] Fault` di Tab 4 -> tunjukkan `T3` timeout (`3.0s`) -> `ESCALATED` -> *degraded backup* `Pak Tani` menyelesaikan `T3` + `T4`.
   - Tekan `[2] Perang Harga` untuk Prisoner's Dilemma (*Commit-Reveal*, matriks payoff, perubahan harga di Toko, serta baris `Ronde terakhir` pasca-resolusi).
   - Tekan `[3] Injection` untuk memperlihatkan blokir guardrail + pembatasan *blast radius*.
   - Tekan `[R] Replay` dan `[0] Reset` (mereset seluruh skenario ke `DEFAULT`).
   - Sajikan tabel `C0/C1/C1b/C2` normal vs *fault* beserta 5 limitasi jujur.
3. **Verifikasi Otomatis Keseluruhan:**
   - Full Repository Suite (**310 / 310 test OK**): `PYTHONPATH=src python3 -m unittest discover -s tests`
   - Golden Path Headless Tab 4 (`F12 -> 1 -> 5 -> 2 -> 3 -> 4 -> R -> 0`): `PYTHONPATH=src python3 tools/golden_path.py`
   - Benchmark & Ablasi (mode mock): `PYTHONPATH=src python3 tools/eval_llm_mas.py`
   - Mode Model Nyata (env `LLM_PROVIDER`, `LLM_MODEL` wajib untuk `anthropic`, & API key wajib diset; output otomatis ke `docs/report_data/eval_real_llm_<provider>_<model>_<hints-on|off>_<run_id>.json`): `LLM_PROVIDER=anthropic LLM_MODEL=claude-haiku-5-5 PYTHONPATH=src python3 tools/eval_llm_mas.py --real-llm --pd-rounds 5 --runs 3 --pd-hints on --max-attempts 400 --yes`
   - Uji headless 120 frame: `SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy PYTHONPATH=src python3 src/main.py --selftest 120 --demo-mas`
