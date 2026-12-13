# Peta Berkas Materi MCP, LLM Agent, dan MAS (Eldoria)

Dokumen ini merangkum seluruh berkas di repositori yang berkaitan langsung dengan implementasi **Model Context Protocol (MCP)**, **LLM Agent**, dan **Multi-Agent System (MAS)** pada asisten pemain (**Diki** & **Dipi**).

---

## 1. Model Context Protocol (MCP)
Menghubungkan proses game (60 FPS) dengan proses agen AI di luar game melalui HTTP lokal (`StreamableHTTP` pada `http://127.0.0.1:8765/diki` dan `/dipi`).

| Berkas | Peran Utama |
| :--- | :--- |
| `src/mcp_server/server.py` | Server MCP (`Starlette` + `Uvicorn`), definisi skema tool (`get_state`, `run_skill`, `post_message`), rate limiter (`10` panggilan tulis/`10` detik), serta `_with_error_hint` & `_ERROR_HINTS` untuk petunjuk perbaikan error. |
| `src/mcp_bridge/bridge.py` | Antrean perintah *thread-safe* (`CommandQueue`) dan sinkronisasi *snapshot* dari *thread* MCP ke *main thread* game. |
| `src/mcp_bridge/tools.py` | Penghubung eksekusi tool MCP (`tool_get_state`, `tool_run_skill`, `tool_post_message`) ke koordinator game. |
| `src/mcp_bridge/config.py` | Konfigurasi izin tool, daftar **12 skill resmi** per peran (`ROLE_SKILLS`), dan batas pesan antar-asisten (`MAX_PEER_MSGS_PER_ORDER = 2`). |

---

## 2. LLM Agent
Menjalankan "otak" pengambil keputusan di proses terpisah agar tidak memblokir FPS game.

| Berkas | Peran Utama |
| :--- | :--- |
| `agents/host.py` | Proses host independen (`AgentHostRunner`), bangun *event-driven* saat ada order/request baru, *rate guard* (6/12 RPM), `keepalive` `get_state` tiap `1,2s`, memori jangka pendek (`MAX_CONTEXT_TURNS = 8`), & memori catatan lokal (`LocalNoteMemory`, maks. `20` catatan) via tool `remember`. |
| `agents/llm_client.py` | Klien HTTP OpenAI-compatible (Gemini, Groq, OpenRouter, Ollama) beserta penanganan *retry* & *backoff* saat limit `429`. |
| `agents/prompts/companion.md` | *System prompt* bersama untuk Diki & Dipi: aturan 12 skill, pembagian tugas paralel `@semua`, mode `MULTI-STEP`, dan aturan penolakan perintah di luar kemampuan. |
| `agents/scripted_host.py` | Mode cadangan **`SKRIP`** deterministik (berbasis pencocokan kata kunci, `0` panggilan LLM) jika API tidak tersedia atau kuota habis. |

---

## 3. Multi-Agent System (MAS) & Eksekusi Game
Mengatur koordinasi paralel antara Diki dan Dipi tanpa bentrok serta mengeksekusi aksi fisik di dunia game.

| Berkas | Peran Utama |
| :--- | :--- |
| `src/mcp_bridge/companions.py` | `CompanionContractManager`: koordinator deterministik yang mengelola antrean order (`OPEN`, `RUNNING`, `BLOCKED`, `DONE`, `FAILED`), klaim anti-dobel (`already_claimed`), mode `1-SKILL` vs `MULTI-STEP [M]`, radius ancaman goblin (`GOBLIN_THREAT_RADIUS = 380.0`), deteksi offline (`> 3s`), & templat balasan natural. |
| `src/multiagent/ledger.py` | `TaskLedger`: penguncian sumber daya atomik (`acquire_lock`, `release_lock`, `release_all_for`) untuk `koin`, `target:<id>`, `plot:<id>`, `gather:<res>`, `craft:*`, `heal:hero`. |
| `src/multiagent/board.py` | `MessageBoard`: papan pesan bersama untuk `PEMAIN`, `Diki`, dan `Dipi`. |
| `src/planning/companion.py` | `CompanionNPC`: eksekusi fisik **12 skill** (`follow_player`, `stay_put`, `go_to`, `heal_player`, `buy_item`, `sell_item`, `hunt_goblin`, `harvest_farm`, `plant_crop`, `gather_resource`, `craft_key`, `craft_potion`) dan *pathfinding* A\* di 60 FPS. |

---

## 4. Antarmuka, Peluncur, & Pengujian

| Berkas | Peran Utama |
| :--- | :--- |
| `src/main.py` | *Entry point* game (`--mcp-server --companions`), *shortcut* panel `F12`, toggle mode `[M]`, toggle log `[L]`, & input chat `[Enter]`. |
| `src/planning/planner_ui.py` | Tampilan Panel Pemantauan LLM/MAS (`F12`, Tab 4): daftar order, *lock* aktif, status koneksi (`LLM`/`SKRIP`/`off`), chat, dan tab `Log`. |
| `tools/run_demo.py` | Skrip peluncur terpadu untuk menjalankan game + dua host (`diki` & `dipi`) dalam satu perintah. |
| `tests/test_companions.py` | 19 unit & integration test untuk perilaku Diki & Dipi (paralelisme, lock, failover, `stay_put`, `go_to`, `heal_player`, dan penutupan order *unsupported*). |
| `tests/test_mcp_server.py` | Pengujian server MCP (`StreamableHTTP`), validasi skema, rate limit, dan *benchmark* latensi. |
| `tests/test_mcp_bridge.py` | Pengujian antrean `CommandQueue` & kontrak bridge. |
| `tests/test_m3_host.py` | Pengujian siklus *host* agen LLM, memori, & *rate guard*. |

---

## 5. Peta Cepat Slide Presentasi -> Berkas Terkait

- **Slide 4–6 (Arsitektur, MCP, & Pengaman):** `src/mcp_server/server.py`, `src/mcp_bridge/bridge.py`, `src/mcp_bridge/tools.py`, `src/mcp_bridge/config.py`
- **Slide 7–9 (PEAS, Cara Kerja LLM, & Mengapa LLM):** `agents/host.py`, `agents/llm_client.py`, `agents/prompts/companion.md`, `agents/scripted_host.py`
- **Slide 10–12 (Koordinasi MAS, Komunikasi, & Kegagalan):** `src/mcp_bridge/companions.py`, `src/multiagent/ledger.py`, `src/multiagent/board.py`
- **Slide 13–19 (Alur End-to-End, Panel, & Pengujian):** `src/main.py`, `src/planning/companion.py`, `src/planning/planner_ui.py`, `tools/run_demo.py`, `tests/test_companions.py`

