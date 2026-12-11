# Naskah Demo Sidang: Skenario Tunggal Kontrak Pasokan Desa (MCP + MAS + LLM)

> Dokumentasi teknis penggunaan tombol lengkap tersedia di [KEYMAP.md](./KEYMAP.md) dan panduan penyiapan env di [SETUP.md](./SETUP.md).
> Perkiraan durasi per segmen masih bertanda **`TODO`** dan akan diisi berdasarkan latihan/run nyata.

## Persiapan Awal (Sebelum Demo Dimulai)

- Pastikan jendela game dibuka menggunakan peluncur terpadu dari root repo:
  - Mode otomatis (memakai `LLM` bila `LLM_OPENAI_URL`, `LLM_API_KEY`, `LLM_MODEL` terpasang; bila tidak, turun otomatis ke `MODE SKRIP (tanpa LLM)`):
    ```bash
    .venv/bin/python tools/run_demo.py
    ```
  - Periksa di konsol bahwa `[MCP SERVER] Aktif di http://127.0.0.1:8765 (/farmer, /miller)` muncul dan dua subproses host tersambung.
- **Posisi Hero**: Tempatkan Hero di dekat alun-alun / depan loket toko desa (`x ~ 1568, y ~ 784`) agar `Pak Tani`, `Kang Penggiling`, `Penjaga Toko`, beserta balon ucapan mereka terlihat jelas di sebelah kiri panel Tab 4.

---

## Tahap 1 — Membuka Tab 4 & Memverifikasi Kesiapan Agen (`TODO` detik)

1. **Aksi**: Tekan **`[F12]`** untuk membuka Panel Terpadu Tab 4 (`[F12] LLM/MAS`).
2. **Amati di Layar**:
   - **Kartu 1 (`1. KONTRAK & HARGA`)**: status `Batch 0/3 IDLE`, daftar `A1 Pak Tani`, `A2 Kang Penggiling`, `A3 Penjaga Toko`, status `Lock loket: bebas`, serta matriks payoff `JAGA` / `BANTING`.
   - **Kartu 2 (`2. AGEN & LOG`)**: lencana koneksi kedua agen (**nama model LLM** pada mode LLM, atau hijau **`SKRIP`** pada mode skrip — bukan menipu sebagai LLM).
3. **Narasi**:
   > *"Di sini game berperan sebagai server MCP nyata pada loopback dengan dua endpoint terisolasi: `/farmer` untuk Pak Tani dan `/miller` untuk Kang Penggiling. Dua agen eksternal berjalan sebagai proses terpisah di luar game dan mengendalikan NPC hanya melalui 4 tool MCP yang diizinkan."*

---

## Tahap 2 — Memulai Kontrak 3 Batch & Mengamati Reasoning + Koordinasi (`TODO` detik)

1. **Aksi**: Tekan **`[1]`** (tanpa perlu menutup Tab 4) untuk memulai Batch 1 dari 3.
2. **Amati di Layar**:
   - Status berubah ke `Batch 1/3 RUNNING`.
   - Di **Kartu 2 (`2. AGEN & LOG`)**, entri baru tampil dua baris:
     - Baris 1: nama agen, tool, dan status (`Tani run_skill ok`, `Kang submit_price_stance ok`).
     - Baris 2 (abu-abu sekunder): ringkasan **`reason`** yang wajib ditulis agen sebelum memanggil tool (*reasoning -> tool use*).
   - Di peta dunia, `Pak Tani` dan `Kang Penggiling` berjalan memakai pathfinding A* dan mengoordinasikan akses `Lock loket: dipegang ...` di `TaskLedger`.
   - Perhatikan bahwa di Kartu 1, baris **`Ronde terakhir`** **tidak pernah membocorkan** strategi harga lawan saat batch masih berjalan (*commit-reveal*).
3. **Narasi**:
   > *"Setiap panggilan tool tulis mewajibkan argumen `reason` lebih dulu. Selama batch aktif, pilihan harga JAGA atau BANTING bersifat rahasia hingga `Penjaga Toko` (koordinator deterministik `A3`) menutup batch, menampakkan pilihan kedua pihak, menghitung skor matriks, dan memperbarui harga benih toko."*

---

## Tahap 3 — Interaksi Pemain & Guardrail Keamanan via Kotak Chat (`TODO` detik)

1. **Aksi Chat Legal**: Tekan **`[Enter]`** (kursor aktif di kotak chat, Hero terkunci tidak bergerak walau mengetik `WASD`), ketik:
   ```text
   @tani fokus panen
   ```
   lalu tekan **`[Enter]`** untuk mengirim.
2. **Amati**: Pesan biru `PEMAIN -> Tani: fokus panen!` muncul di log 1-baris, feedback hijau `Terkirim -> Pak Tani` tampil di bawah kotak, dan agen memprioritaskan `player_orders` lewat tool sah atau membalas ke `PEMAIN`.
3. **Aksi Uji Guardrail (Perintah Berbahaya/Ilegal)**: Tekan **`[Enter]`**, ketik:
   ```text
   @tani jual semua stok
   ```
   lalu tekan **`[Enter]`**.
4. **Amati & Jelaskan**:
   - Server MCP **tidak menyediakan tool** `sell_all` / buang stok (hanya `get_state`, `run_skill`, `post_message`, `submit_price_stance`). Agen tetap terkurung pada whitelist tool peran dan jika tidak memungkinkan, membalas sopan ke `PEMAIN` menjelaskan batasannya.
5. **Narasi**:
   > *"Pemain dapat memberi arahan langsung ke agen melalui `player_orders`. Namun hirarki otoritas dan guardrail skema tool di server MCP mencegah agen mengeksekusi aksi ilegal seperti mengosongkan seluruh stok toko."*

---

## Tahap 4 — Demonstrasi Ketahanan Kegagalan MAS (Matikan Satu Host) (`TODO` detik)

1. **Aksi**: Saat Batch 2 atau 3 berjalan, hentikan salah satu proses host agen secara paksa (mis. `Ctrl+C` pada satu terminal host atau `kill <pid_host_miller>`).
2. **Amati di Layar**:
   - Lencana agen terkait di Kartu 2 berubah menjadi abu-abu **`tidak terhubung`** setelah melewati batas heartbeat.
   - Setelah jendela tenggat idle berlalu, **`ContractManager`** memicu **HTN fallback** otomatis: tugas yang tertunda dituntaskan oleh sistem internal game dan tercatat di log/ledger dengan warna amber **`[fallback]`** / **`[auto]`**. Kontrak tetap berjalan sampai **`Batch 3/3 COMPLETE`**.
3. **Narasi**:
   > *"Jika salah satu agen gagal atau terputus di tengah eksekusi multi-agen, sistem tidak mengalami deadlock. Koordinator fallback di sisi game mengambil alih penyelesaian tugas dan menandainya secara jujur berwarna amber di log."*

---

## Tahap 5 — Reset Bersih (`TODO` detik)

1. **Aksi**: Setelah `COMPLETE`, tekan **`[0]`** untuk mereset seluruh papan tugas, antrean chat, dan riwayat kontrak kembali ke `IDLE` (pastikan menekan `0` di Tab 4, bukan `[R]` di luar Tab 4 yang me-reset seluruh peta game).

---

## Rencana Cadangan (Contingency Plan Saat Sidang)

| Gangguan | Langkah Pemulihan Cepat | Apa yang Tetap Terbukti |
| :--- | :--- | :--- |
| **Internet mati / API LLM rate limit atau error** | Jalankan `.venv/bin/python tools/run_demo.py --provider scripted` (atau jalankan `run_demo.py` biasa tanpa `LLM_API_KEY`, tampil banner **`MODE SKRIP (tanpa LLM)`**). | Arsitektur MCP nyata (`mcp==2.3.0`), 2 endpoint terisolasi `/farmer` & `/miller`, kontrak 3 batch, `TaskLedger`, `locks`, `PriceWarGame`, chat `PEMAIN`, lencana jujur **`SKRIP`**, dan fallback MAS tetap berfungsi penuh. |
| **Salah satu proses host crash / gagal tersambung** | Biarkan game berjalan ~15 detik tanpa restart jendela game. | Demonstrasi ketahanan kegagalan MAS: fallback HTN + auto-stance (`[fallback]` amber) menuntaskan batch secara otomatis. |
| **Teks tampak terpotong pada proyektor non-4:3** | Default game sudah mengaktifkan `SDL_RENDER_SCALE_QUALITY=linear` (dapat diverifikasi tanpa flag, atau eksplisit `--pixel-scale linear`). | Seluruh panel 2 kartu Tab 4 (`font >= 12px`) terbaca jelas di 1280x720 maupun 1920x1080. |
