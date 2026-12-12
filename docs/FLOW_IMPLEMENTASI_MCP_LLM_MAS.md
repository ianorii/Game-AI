# Flow & Implementasi MCP, LLM Agent, dan MAS (Diki & Dipi)

Dokumen ini menjelaskan **alur eksekusi (*end-to-end flow*)** serta **implementasi teknis per komponen** untuk sistem dua asisten pemain (**Diki** & **Dipi**) di *Eldoria: Sunnyside Isle*.

---

## 1. Diagram Alur End-to-End (Perintah Pemain → Aksi Dunia Nyata)

```mermaid
sequenceDiagram
    autonumber
    actor P as PEMAIN (UI [F12])
    participant CM as CompanionContractManager
    participant Q as CommandQueue & Executor
    participant MCP as MCPGameServer (/diki, /dipi)
    participant H as AgentHostRunner (host.py)
    participant LLM as LLM API (OpenAI-compat)
    participant NPC as CompanionNPC (A* & World)

    P->>CM: player_say("@semua beli bibit lobak")
    CM->>CM: Buat order #id (status OPEN), post ke MessageBoard, seq++
    H->>MCP: get_state() (polling tiap 0.5s)
    MCP-->>H: Snapshot JSON (orders, locks, goblins, world, seq)
    Note over H: Bangun hanya jika ada order OPEN / REQUEST / retry
    H->>LLM: chat_completion(system_prompt + snapshot, 3 tools)
    LLM-->>H: tool_call: run_skill(reason, name="buy_item", item="seeds_radish", order_id)
    H->>MCP: call_tool("run_skill", args)
    MCP->>Q: push(Command) & tunggu future (CMD_TIMEOUT=3s)
    Q->>CM: trigger_run_skill() -> cek busy, dedupe order_id, acquire_lock("koin")
    alt Lolos lock & validasi
        CM->>NPC: set_goal("buy_item", ...)
        CM-->>MCP: {ok: true, status: "accepted"}
        NPC->>NPC: Jalan A* ke Toko -> beli item -> _finish_task()
        NPC->>CM: _on_companion_task_complete()
        CM->>CM: Release lock "koin", status=DONE, post balasan templat, seq++
    else Sudah diklaim rekan
        CM-->>MCP: {ok: false, error_type: "already_claimed"}
    end
```

---

## 2. Alur Eksekusi Langkah demi Langkah

1. **Peluncuran Proses ([run_demo.py](file:///mnt/kuliah/smt3/AI/Game%20AI/tools/run_demo.py)):**
   - Menjalankan proses utama game (`src/main.py --mcp-server --companions`) yang menyalakan `MCPGameServer` di `127.0.0.1:8765`.
   - Menunggu port TCP siap, lalu menjalankan 2 subproses agen independen:
     - Mode LLM: `agents/host.py --role diki --url http://127.0.0.1:8765/diki` dan `--role dipi --url http://127.0.0.1:8765/dipi`.
     - Mode cadangan offline (`--provider scripted`): `agents/scripted_host.py` dengan header `X-Agent-Label: SKRIP`.

2. **Input Perintah Pemain ([companions.py](file:///mnt/kuliah/smt3/AI/Game%20AI/src/mcp_bridge/companions.py)):**
   - Pemain mengetik di kotak chat Tab 4 `[F12]` (atau menekan `[1]` untuk preset bergilir).
   - `CompanionContractManager.player_say()` mem-parsing tag `@diki` / `@a1` / `@asisten1`, `@dipi` / `@a2` / `@asisten2`, atau `@semua` (tanpa awalan otomatis ke `@semua`).
   - Order disimpan dengan `status_by_role = "OPEN"` dan pesan `PLAYER_ORDER` diposting ke `MessageBoard`, lalu `seq` dinaikkan.

3. **Polling & Kebijakan Bangun Agen ([host.py](file:///mnt/kuliah/smt3/AI/Game%20AI/agents/host.py)):**
   - Setiap `0.5` detik (`POLL_INTERVAL_SEC`), `AgentHostRunner` memanggil `get_state()` lewat `RoleMCPAdapter` (`agents/mcp_adapter.py`).
   - Host **tidak memakai heartbeat** untuk memanggil LLM dan **tidak bangun** pada perubahan `seq` biasa.
   - LLM dipanggil **hanya** jika:
     1. Ada order baru dengan `my_status == "OPEN"` untuk dirinya,
     2. `wake_request_id` naik (rekan mengirim `post_message(..., intent="REQUEST")`), atau
     3. Retry transien (`429` / timeout) dengan jadwal backoff `2s → 4s → 8s`.
   - Selama menunggu API LLM atau tidur backoff, host tetap mengirim ping `get_state` tiap `1.2s` (`_llm_call_with_keepalive` & `_sleep_with_keepalive`) agar server tidak mengira host offline.

4. **Keputusan LLM & Pemanggilan Tool MCP ([llm_client.py](file:///mnt/kuliah/smt3/AI/Game%20AI/agents/llm_client.py), [server.py](file:///mnt/kuliah/smt3/AI/Game%20AI/src/mcp_server/server.py)):**
   - `OpenAICompatClient` mengirim system prompt ([companion.md](file:///mnt/kuliah/smt3/AI/Game%20AI/agents/prompts/companion.md) + persona `Diki`/`Dipi` + 5 catatan `LocalNoteMemory`), riwayat ringkas (`<= 8` giliran), dan snapshot `get_state` terbaru ke `/chat/completions`.
   - `raw_message` respons model diteruskan apa adanya (*verbatim* `deepcopy`) di langkah berikutnya agar *tool call* tetap kompatibel lintas putaran.
   - `MCPGameServer` menerima panggilan tool di endpoint `/diki` atau `/dipi`, membuang field `role` dari payload klien, memvalidasi skema & rate limit tulis (`10` call / `10` detik), lalu meneruskannya ke `CommandQueue`.

5. **Eksekusi Thread-Safe, Lock, & Penyelesaian ([bridge.py](file:///mnt/kuliah/smt3/AI/Game%20AI/src/mcp_bridge/bridge.py), [companion.py](file:///mnt/kuliah/smt3/AI/Game%20AI/src/planning/companion.py)):**
   - Di setiap frame main loop Pygame, `Executor.pump()` mengambil maksimal `MAX_CMDS_PER_FRAME` (`8`) perintah dari `CommandQueue` dan mengeksekusinya di main thread agar aman terhadap state Pygame.
   - `trigger_run_skill()` memeriksa status sibuk, klaim `order_id`, dan mengambil lock di `TaskLedger`. Bila sah, `CompanionNPC.set_goal()` memulai navigasi A* dan aksi fisik.
   - Saat selesai (`_finish_task`), callback `_on_companion_task_complete` langsung melepas seluruh lock milik asisten tersebut, menandai order `DONE`/`FAILED`, membuka kembali order `BLOCKED` yang menunggu, dan memposting balasan templat ke `PEMAIN` (0 panggilan LLM).

---

## 3. Rincian Implementasi per Komponen

### A. Lapisan MCP (`src/mcp_server/` & `src/mcp_bridge/`)
| Berkas | Peran & Mekanisme Utama |
| :--- | :--- |
| [server.py](file:///mnt/kuliah/smt3/AI/Game%20AI/src/mcp_server/server.py) | Server `StreamableHTTP` (`mcp==2.3.0`, uvicorn lokal `127.0.0.1`). Mengekspos `/diki` & `/dipi` saat `--companions` aktif, mendefinisikan skema 3 tool (`get_state`, `run_skill`, `post_message`), mengikat `role` ke endpoint, `_WriteRateLimiter` (`10/10s`), serta `_RoleHeaderASGIWrapper` untuk `X-Agent-Label`. |
| [tools.py](file:///mnt/kuliah/smt3/AI/Game%20AI/src/mcp_bridge/tools.py) | Validasi peran, validasi wajib argumen `reason` pertama (`<= 25` kata), validasi whitelist enum `ROLE_SKILLS`, normalisasi parameter `item`/`qty`/`target_id`/`plot_id`/`order_id`, dan validasi `intent` (`INFO` / `REQUEST`). |
| [bridge.py](file:///mnt/kuliah/smt3/AI/Game%20AI/src/mcp_bridge/bridge.py) | `CommandQueue` thread-safe, `Executor.pump()`, `SnapshotPublisher` (interval `0.25s` atau saat state berubah), dan pelacakan status koneksi per peran (`connection_status`, `agent_labels`). |
| [config.py](file:///mnt/kuliah/smt3/AI/Game%20AI/src/mcp_bridge/config.py) | Konstanta `COMPANION_ROLES = ("diki", "dipi")`, `ROLE_TOOLS`, `ROLE_SKILLS`, `VALID_COMPANION_INTENTS`, cooldown chat (`2.0s`), batas pesan (`140` char), dan `OFFLINE_REPLY_DELAY` (`3.0s`). |

### B. Lapisan LLM Agent (`agents/`)
| Berkas | Peran & Mekanisme Utama |
| :--- | :--- |
| [host.py](file:///mnt/kuliah/smt3/AI/Game%20AI/agents/host.py) | `AgentHostRunner` dengan `LocalNoteMemory` (`agents/memory_<role>.json`), `HostJSONLLogger` (`logs/host/*.jsonl`), batas laju `COMPANION_MAX_CALLS_PER_MIN = 6`, maks `3` step/siklus, backoff `429` dengan keepalive `get_state`, dan pelaporan otomatis bila kuota habis setelah 6 retry. |
| [llm_client.py](file:///mnt/kuliah/smt3/AI/Game%20AI/agents/llm_client.py) | Klien HTTP (`httpx`) ke endpoint `/chat/completions` OpenAI-compatible (`LLM_OPENAI_URL`, `LLM_API_KEY`, `LLM_MODEL`), sanitasi secret dari log, dan pelestarian `raw_message` verbatim. |
| [mcp_adapter.py](file:///mnt/kuliah/smt3/AI/Game%20AI/agents/mcp_adapter.py) | Klien `ClientSession` (`streamable_http_client`) yang mengambil daftar tool MCP dari server, mengonversinya ke format `openai_tools`, serta mengirim header `X-Agent-Label`. |
| [companion.md](file:///mnt/kuliah/smt3/AI/Game%20AI/agents/prompts/companion.md) | Prompt sistem bersama dengan injeksi persona 1 kalimat (`Diki` sigap vs `Dipi` teliti), aturan order `OPEN`, penanganan error klaim, dan batas kepercayaan pesan rekan. |
| [scripted_host.py](file:///mnt/kuliah/smt3/AI/Game%20AI/agents/scripted_host.py) | Host deterministik (`SKRIP`) dengan pemetaan kata kunci → skill (`beli`, `buru`/`goblin`, `panen`/`siram`, `ikut`) untuk demo/uji tanpa API key. |

### C. Lapisan MAS & Eksekusi Dunia (`src/mcp_bridge/companions.py`, `src/multiagent/`, `src/planning/`)
| Mekanisme MAS | Implementasi Konkret |
| :--- | :--- |
| **Koordinator Hybrid** | `CompanionContractManager` ([companions.py](file:///mnt/kuliah/smt3/AI/Game%20AI/src/mcp_bridge/companions.py)) menjadi satu-satunya otoritas klaim, lock, dan status order antara `Diki` dan `Dipi`. |
| **Anti-Dobel Pembelian (`buy_item`)** | Lock `koin` di `TaskLedger` + kunci klaim `(order_id, buy:<item>)`. Pembelian kedua pada order yang sama ditolak `already_claimed`; jika koin kurang ditolak `insufficient_coins` dan lock langsung dilepas. |
| **Pembagian Target (`hunt_goblin`)** | Lock `target:<gob_id>` (`g0`, `g1`, ...). Pemanggilan tanpa `target_id` otomatis memilih goblin terdekat yang belum diklaim rekan; jika semua target terkunci mengembalikan `no_free_target`. |
| **Anti-Dobel Ladang (`harvest_farm`)** | Lock `plot:<plot_id>` dan klaim order `harvest` agar petak yang sama tidak dipanen/disiram dua kali. |
| **Antrean Sibuk** | Jika `run_skill` dipanggil saat `status == "EXECUTING"`, server mengembalikan `busy` dan menandai order sebagai `BLOCKED`, lalu mengembalikannya ke `OPEN` saat skill aktif selesai. |
| **Komunikasi Selektif** | `post_message` menerima `intent="INFO"` (tidak membangunkan LLM rekan) dan `intent="REQUEST"` (menaikkan `wake_request_id` rekan), dibatasi maks `2` pesan peer per order. |
| **Fault Tolerance** | Bila koneksi host putus `> 3.0s`, `update()` dan `mark_role_offline()` melepas seluruh lock milik peran tersebut, mengizinkan rekan mengambil alih order `@semua`, dan mengirim pesan `"<Nama> sedang offline, coba @<rekan>"`. |
| **Aktor Dunia (`CompanionNPC`)** | [companion.py](file:///mnt/kuliah/smt3/AI/Game%20AI/src/planning/companion.py) menjalankan 4 skill dengan navigasi A*, offset posisi berbeda (`Diki` kanan `+34 px` / `shorthair`, `Dipi` kiri `-34 px` / `longhair`), dan callback `_on_companion_task_complete`. |

