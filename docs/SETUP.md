# Panduan Setup & Sidang: Eldoria Sunnyside Isle (MCP + MAS + LLM)

Panduan ini menyiapkan lingkungan **laptop sidang** secara reproducible dengan `pygame` sistem dan `venv` terisolasi.

## 1. Persiapan Environment Laptop Sidang (Linux)

1. Pastikan paket `pygame` sistem dan Python 3 sudah terpasang (agar tidak mengompilasi `pygame` dari sumber saat membuat `venv`):
   ```bash
   python3 -c "import pygame; print(pygame.__version__)"
   ```
2. Buat virtual environment dengan mewarisi `pygame` sistem, lalu pasang `mcp` dan `httpx`:
   ```bash
   python3 -m venv --system-site-packages .venv
   source .venv/bin/activate
   pip install mcp httpx
   ```

## 2. Variabel Environment LLM (Tanpa Menyimpan Kunci ke Berkas)

Salin blok ini di terminal saat ingin memakai mode **LLM nyata** (ganti `<...>` tanpa tanda kutip berlebih; `read -s` mencegah API key tercatat di riwayat shell):

```bash
export LLM_OPENAI_URL=https://generativelanguage.googleapis.com/v1beta/openai/
read -s LLM_API_KEY; export LLM_API_KEY
export LLM_MODEL=<nama_model>
# Opsional:
# export LLM_MAX_TOKENS=1024
# export LLM_REASONING_EFFORT=minimal
```

> Catatan: Bila `LLM_API_KEY` tidak dipasang, game tetap dapat dijalankan penuh memakai mode cadangan **scripted** (`--provider scripted` / fallback otomatis pada `auto`) dengan lencana jujur `SKRIP`.

## 3. Pemeriksaan Cepat Pra-Sidang (1 Perintah)

Jalankan perintah berikut untuk mengecek versi `python`, `pygame`, `mcp`, serta status terpasangnya env var **tanpa pernah mencetak isi API key**:

```bash
.venv/bin/python -c "import os, sys, pygame, mcp; print('python:', sys.version.split()[0], '| pygame:', pygame.__version__, '| mcp:', getattr(mcp, '__version__', 'installed'), '| env:', {k: bool(os.environ.get(k)) for k in ('LLM_OPENAI_URL', 'LLM_API_KEY', 'LLM_MODEL')})"
```

Setelah env terpasang, uji koneksi 2-langkah LLM sebelum demo:

```bash
.venv/bin/python agents/smoke_llm.py
```

## 4. Menjalankan Demo

- **Otomatis** (`llm` bila env lengkap, selain itu `scripted` dengan label jujur):
  ```bash
  .venv/bin/python tools/run_demo.py
  ```
- **Mode LLM eksplisit**:
  ```bash
  .venv/bin/python tools/run_demo.py --provider llm
  ```
- **Mode cadangan berskrip eksplisit (`SKRIP`)**:
  ```bash
  .venv/bin/python tools/run_demo.py --provider scripted
  ```
- **Skala linear (opsional jika layar non-4:3 seperti 1280x720 / 1920x1080 teks terlihat terpotong saat nearest-neighbor)**:
  ```bash
  SDL_RENDER_SCALE_QUALITY=linear .venv/bin/python tools/run_demo.py
  ```

Di jendela game: tekan **`F12`** (buka Tab 4 `LLM/MAS`), lalu **`1`** untuk memulai Kontrak Pasokan Desa (3 batch), **`Enter`** untuk mengirim instruksi chat `PEMAIN` (`@tani`, `@kang`, `@semua`), dan **`0`** untuk mereset kontrak. Tekan `Ctrl+C` di terminal untuk menghentikan game dan kedua proses host dengan bersih.
