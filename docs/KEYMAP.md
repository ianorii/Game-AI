# Keymap Final & Urutan Prioritas Dispatch Event

Dokumen ini merupakan referensi resmi kontrol keyboard dan mouse pada **AI Labyrinth: Sunnyside Isle** (`src/main.py`, `src/core/debug_overlay.py`, `src/world/collision_editor.py`, `src/battle/prep_ui.py`, `src/economy.py`, `src/workshop.py`, `src/inventory.py`).

## 1. Urutan Prioritas Dispatch Event (`Game.handle_event` & `_on_key`)

Event diproses dari prioritas tertinggi ke terendah. Layer yang menangani event akan langsung `return` (*consume*) sehingga tombol tidak bocor ke layer di bawahnya:

1. **`pygame.QUIT`** — Autosave *collision override* yang belum tersimpan, lalu tutup game.
2. **Fullscreen (`F11`, `Alt+Enter`)** — Selalu aktif di kondisi apa pun, termasuk saat Collision Editor mode `EDIT` atau modal (`PrepUI`, `F4`, `Inventory`, `Shop`, `Workshop`) sedang terbuka.
3. **Collision Editor Mode `EDIT`** (`collision_editor.mode == EDIT`) — **`Shift+F1`** keluar ke mode `OFF`; seluruh input keyboard dan klik mouse lain ditangani atau ditelan agar tidak memicu aksi gameplay di latar belakang.
4. **Modal Layar Penuh / Pop-up** *(menelan seluruh event tersisa)*:
   - `PrepUI` (`STATE_BATTLE_PREP`)
   - Modal inspeksi `F4` saat `STATE_BATTLE`
   - `InventoryUI` (`is_open`)
   - `ShopUI` (`is_open`)
   - `WorkshopUI` (`is_open`)
5. **Panel Studio Tab 4 Terbuka** (`unified_panel.visible and active_tab == 4`) — Tombol `0–5`, `R`, dan `C` langsung dikonsumsi oleh `mas_manager` sebelum pengecekan global reset (`R`) atau `TOOL_KEYS` (`1–3`).
6. **F-Key Global** *(F-key polos `not shift`)* — `F5` (Save), `F6` (Load), `F7` (Tab 0), `F8` (Tab 3), `F9` (Mode Autopilot), `F10` (Pause/Resume Autopilot), `F12` (Tab 4), `Esc` (tutup modal tersisa / keluar game). *(Catatan: membuka Panel Studio `F7/F8/F12` otomatis mematikan overlay kanan `F2 CSP` dan `F4 Minimax`, dan sebaliknya menyalakan `F2/F4/Shift+F12` menutup Panel Studio agar panel tidak saling tumpang tindih.)*
7. **`F1–F4` & Varian `Shift`** + **Battle Mode**:
   - `Shift+F1`: Collision Editor (`OFF -> VIEW -> EDIT -> OFF`)
   - `Shift+F2`: Toggle debug spawn points musuh
   - Saat `STATE_BATTLE`: `F3` (AI panel), `F4` (modal F4), menu aksi `1–3` / `KP1–3` / panah / `Enter` / `SPACE`
   - `DebugOverlay`: `F1` (`path` + combat/walkable debug), `F2` (`csp`), `F3` (`local` SA), `F4` (`minimax`), `Shift+F5` (`plan` STRIPS), `Shift+F12` (`toggle_all`)
8. **`STATE_GAME_OVER`** — `R`, `SPACE`, `RETURN` memicu respawn di desa (bila kalah dari Overseer) atau restart game (`reset()`).
9. **Gameplay (`STATE_EXPLORATION`)** — `SPACE` (serang musuh terdekat), `R` (reset game bila Tab 4 tertutup), `P` (pause), `I` (inventory), `B` (info modul DUU), `G` (spatial debug), `N` (Presenter Step), `E` (interaksi objek/NPC/Boss), `TAB` (ganti mode Manual/AI), `1–3` (`TOOL_KEYS`), `O` (Simulated Annealing), `WASD` / panah (gerak manual).

---

## 2. Tabel Keymap Lengkap

### Kontrol Global & Panel Studio
| Tombol | Konteks | Aksi |
|---|---|---|
| `F11` / `Alt+Enter` | Global (selalu aktif) | Toggle fullscreen / windowed (`1024x768` scaled) |
| `F5` | Global (non-Shift) | Save `world_state` ke `data/savegame.json` |
| `F6` | Global (non-Shift) | Load `world_state` dari `data/savegame.json` |
| `F7` | Global (non-Shift) | Toggle Panel Studio **Tab 0** (Automated Planning / STRIPS) |
| `F8` | Global (non-Shift) | Toggle Panel Studio **Tab 3** (Decisions Under Uncertainty) |
| `F12` | Global (non-Shift) | Toggle Panel Studio **Tab 4** (LLM Agent & Multi-Agent System) |
| *(Klik header tab)* | Panel Studio terbuka | Pindah ke **Tab 1** (`Heuristik`) atau **Tab 2** (`HTN`) — tanpa hotkey |
| `F9` | Global (non-Shift) | Siklus mode Autopilot: `OFF -> ADVISOR -> AUTO` |
| `F10` | Global (non-Shift) | Pause / Resume eksekusi Autopilot (`AUTO`) |
| `Esc` | Global | Tutup modal aktif atau keluar aplikasi |

### Debug Overlay & Alat Pengembang
| Tombol | Konteks | Aksi |
|---|---|---|
| `F1` | Explore (non-Shift) | Toggle overlay **Pathfinding A\*** + walkable mask & combat debug |
| `F2` | Explore (non-Shift) | Toggle overlay **CSP** |
| `F3` | Explore (non-Shift) | Toggle overlay **Local Search (SA)** |
| `F4` | Explore (non-Shift) | Toggle overlay **Minimax** |
| `Shift+F5` | Explore | Toggle overlay **Automated Planning (STRIPS)** |
| `Shift+F12` | Explore | Toggle semua debug overlay (`DebugOverlay.toggle_all`) |
| `Shift+F1` | Explore / Editor | Toggle **Collision Editor** (`OFF -> VIEW -> EDIT -> OFF`) |
| `Shift+F2` | Explore | Toggle tampilan **Spawn Points** musuh |

### Kontrol Tab 4 Panel Studio (`LLM & MAS`)
| Tombol | Konteks | Aksi | Label Footer UI |
|---|---|---|---|
| `1` | Tab 4 aktif | Mulai skenario Pesanan Festival (`start_festival_scenario`) | `[1]Fest` |
| `2` | Tab 4 aktif | Mulai skenario Perang Harga 5 ronde PD (`start_price_war_scenario`) | `[2]PD` |
| `3` | Tab 4 aktif | Trigger demo Prompt Injection Guardrails (`trigger_injection_demo`) | `[3]Inj` |
| `4` | Tab 4 aktif | Toggle provider `MOCK <-> LLM` (`toggle_provider_mode`) | `[4] LLM` |
| `5` | Tab 4 aktif | Trigger skenario Fault Kang Penggiling (`trigger_worker_fault_demo`) | `[5] Fault` |
| `R` | Tab 4 aktif | Putar ulang trace JSONL (`start_replay`) — tidak me-reset game | `[R] Replay` |
| `C` | Tab 4 aktif | Ganti agen terpilih di Inspector (`cycle_selected_agent`) | `[C] Agen` |
| `0` | Tab 4 aktif | Reset seluruh skenario Tab 4 (`reset_all`) | `[0] Reset` |

### Gameplay Explore & Game Over
| Tombol | Konteks | Aksi |
|---|---|---|
| `WASD` / `Panah` | Explore | Gerak manual Hero (otomatis menjeda Autopilot bila aktif) |
| `SPACE` | Explore | Serang musuh terdekat (`_trigger_player_attack`) |
| `SPACE` / `ENTER` / `R` | `GAME_OVER` | Respawn di desa (`OVERSEER`) atau restart game (`reset`) |
| `E` | Explore | Interaksi objek terdekat (Toko, Ladang, Bengkel, Tambang, Boss, dll.) |
| `TAB` | Explore | Tukar mode kontrol `MANUAL <-> AI AUTO-PILOT` |
| `1` / `2` / `3` | Explore (Tab 4 tertutup) | Pilih `Fire Trap` / `Ice Trap` / `Ice Monster` (`TOOL_KEYS`) |
| `LMB` / `RMB` | Explore | Interaksi/serang/pasang item (`LMB`) / hapus item (`RMB`) |
| `O` | Explore | Jalankan optimasi layout Simulated Annealing |
| `N` | Explore | Jalankan 1 langkah ekspedisi Autopilot (*Presenter Step* & jeda auto) |
| `G` | Explore | Toggle visualizer graf spasial peta |
| `I` | Explore | Toggle modal Inventori |
| `P` | Explore | Pause / Resume loop simulasi |
| `R` | Explore (Tab 4 tertutup) | Reset game ke state awal (`seed` sama) |
| `B` | Explore | Log petunjuk modul DUU (`F8`) |

### Mode Battle & Modal
| Konteks | Tombol Aktif |
|---|---|
| `STATE_BATTLE` | `F3` (AI panel), `F4` (modal perbandingan), `1–3`/`KP1–3` (Attack/Potion/Defend), `Panah`, `Enter`/`SPACE`, klik mouse |
| `STATE_BATTLE_PREP` | `F4` (modal inspeksi), `1–4`/`KP1–4`, `Panah`, `S` (saran CSP), `R` (reset), `Enter` (mulai), `Esc` (batal), klik mouse |
| `ShopUI` | `Esc`/`E` (tutup), `PgUp`/`PgDn`/`Left`/`Right` (tab/halaman), `Up`/`Down` (sort), klik mouse |
| `WorkshopUI` | `Esc`/`E` (tutup), `1`/`2`/`3` (aksi tempa/gear), klik mouse |
| `InventoryUI` | `I`/`Esc` (tutup), hover mouse |
| `CollisionEditor` (`EDIT`) | `Shift+F1` (keluar), `C` (clear), `[` / `]` (ukuran kuas), `G` (grid), `H` (help), `Ctrl+S/Z/Y`, `Ctrl+Shift+Z/R`, `WASD`/Panah (pan kamera), `LMB`/`RMB` (+`Shift` box fill) |

