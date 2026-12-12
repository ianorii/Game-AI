"""
tools/run_demo.py - Peluncur terpadu Sunnyside Isle (--mcp-server) + dua host MCP (farmer & miller).

Mode provider:
  - `--provider auto` (default): pakai `llm` jika `LLM_API_KEY`, `LLM_OPENAI_URL`, dan `LLM_MODEL`
    terpasang; jika tidak, otomatis pindah ke `scripted` dengan pesan jelas.
  - `--provider llm`: paksa mode LLM (gagal cepat kode 2 jika env belum lengkap).
  - `--provider scripted`: paksa host berskrip deterministik (`X-Agent-Label: SKRIP`).

Ctrl+C (SIGINT/SIGTERM) atau penutupan jendela game menghentikan semua subproses dengan bersih.
"""

from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from typing import Dict, List, Mapping, Optional, Tuple


ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _is_placeholder_key(val: str) -> bool:
    clean = str(val or "").strip().lower()
    if not clean:
        return True
    placeholders = ("isi_api_key", "your_api_key", "<api_key>", "changeme", "xxx")
    return any(clean.startswith(p) or clean == p for p in placeholders)


def resolve_provider(requested: str, env: Optional[Mapping[str, str]] = None) -> Tuple[str, str]:
    """
    Tentukan provider aktual ('llm' atau 'scripted') beserta pesan penjelas.
    Menaikkan ValueError bila `--provider llm` dipilih tetapi env belum lengkap.
    """
    env_map = env if env is not None else os.environ
    raw_key = str(env_map.get("LLM_API_KEY", "")).strip()
    has_key = bool(raw_key) and not _is_placeholder_key(raw_key)
    has_url = bool(str(env_map.get("LLM_OPENAI_URL", "")).strip())
    has_model = bool(str(env_map.get("LLM_MODEL", "")).strip())
    missing = [
        k for k, ok in (("LLM_OPENAI_URL", has_url), ("LLM_API_KEY", has_key), ("LLM_MODEL", has_model))
        if not ok
    ]

    if requested == "scripted":
        return "scripted", "MODE SKRIP (tanpa LLM): dipilih via --provider scripted (agen berlabel SKRIP)."
    if requested == "llm":
        if missing:
            raise ValueError(f"--provider llm membutuhkan env var: {', '.join(missing)}")
        return "llm", f"MODE LLM (model={str(env_map.get('LLM_MODEL')).strip()}): agen MCP terhubung ke API."

    # auto
    if not missing:
        return "llm", f"MODE LLM (model={str(env_map.get('LLM_MODEL')).strip()}): env lengkap terdeteksi."
    return (
        "scripted",
        f"MODE SKRIP (tanpa LLM): {', '.join(missing)} belum terpasang -> agen berskrip berlabel SKRIP.",
    )


def wait_for_tcp_port(host: str, port: int, timeout_sec: float = 15.0) -> bool:
    """Tunggu hingga port MCP server mulai menerima koneksi TCP."""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.4):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def build_host_commands(
    python_exe: str,
    provider: str,
    port: int,
    env: Optional[Mapping[str, str]] = None,
    *,
    companions: bool = False,
) -> List[List[str]]:
    """Bangun perintah CLI untuk subproses host (`farmer`/`miller`/`assistant` atau `diki`/`dipi`)."""
    env_map = env if env is not None else os.environ
    roles = ("diki", "dipi") if companions else ("farmer", "miller", "assistant")
    cmds: List[List[str]] = []
    for role in roles:
        url = f"http://127.0.0.1:{port}/{role}"
        if provider == "llm":
            label = str(env_map.get("LLM_MODEL", "")).strip() or "LLM"
            cmds.append([
                python_exe,
                os.path.join(ROOT_DIR, "agents", "host.py"),
                "--role", role,
                "--url", url,
                "--label", label,
            ])
        else:
            cmds.append([
                python_exe,
                os.path.join(ROOT_DIR, "agents", "scripted_host.py"),
                "--role", role,
                "--url", url,
                "--max-sec", "3600",
            ])
    return cmds


def _terminate_procs(procs: List[subprocess.Popen]) -> None:
    """Hentikan semua subproses anak dengan bersih tanpa meninggalkan proses yatim."""
    for p in procs:
        if p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass
    deadline = time.monotonic() + 3.0
    for p in procs:
        while p.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        if p.poll() is None:
            try:
                p.kill()
            except Exception:
                pass


def run_demo(
    provider_arg: str = "auto",
    port: int = 8765,
    extra_game_args: Optional[List[str]] = None,
    companions: bool = True,
) -> int:
    try:
        provider, banner = resolve_provider(provider_arg)
    except ValueError as exc:
        print(f"[RUN_DEMO ERROR] {exc}", file=sys.stderr)
        return 2

    mode_tag = "2 ASISTEN (Diki & Dipi; Desa HTN 0 LLM)" if companions else "KONTRAK DESA LEGACY (3 agen)"
    print(f"[RUN_DEMO] {banner} | Mode: {mode_tag}")
    py = sys.executable
    child_env = dict(os.environ)
    child_env["MCP_PORT"] = str(int(port))

    game_cmd = [py, os.path.join(ROOT_DIR, "src", "main.py"), "--mcp-server"]
    if companions:
        game_cmd.append("--companions")
    if extra_game_args:
        game_cmd.extend(extra_game_args)

    procs: List[subprocess.Popen] = []
    stop_requested = False

    def _on_sig(signum, frame):
        nonlocal stop_requested
        stop_requested = True

    old_int = signal.signal(signal.SIGINT, _on_sig)
    old_term = signal.signal(signal.SIGTERM, _on_sig)

    try:
        print(f"[RUN_DEMO] Memulai game + MCP server di 127.0.0.1:{port}...")
        game_proc = subprocess.Popen(game_cmd, cwd=ROOT_DIR, env=child_env)
        procs.append(game_proc)

        if not wait_for_tcp_port("127.0.0.1", port, timeout_sec=20.0):
            if game_proc.poll() is not None:
                return int(game_proc.returncode or 1)
            print(f"[RUN_DEMO ERROR] Port MCP {port} tidak siap dalam 20 detik.", file=sys.stderr)
            return 1

        host_slots: List[Dict[str, object]] = []
        for cmd in build_host_commands(py, provider, port, env=child_env, companions=companions):
            print(f"[RUN_DEMO] Menjalankan host: {' '.join(cmd[1:])}")
            hp = subprocess.Popen(cmd, cwd=ROOT_DIR, env=child_env)
            procs.append(hp)
            host_slots.append({"cmd": cmd, "proc": hp, "respawn_at": None})

        if companions:
            print("[RUN_DEMO] Semua proses aktif. Di game tekan [F12] -> [Enter] Chat (@diki @dipi @semua) atau [1] Preset. Ctrl+C untuk berhenti.")
        else:
            print("[RUN_DEMO] Semua proses aktif. Di game tekan [F12] -> [1] Mulai Kontrak. Ctrl+C untuk berhenti.")
        while not stop_requested:
            if game_proc.poll() is not None:
                break
            now_w = time.monotonic()
            for slot in host_slots:
                hp = slot["proc"]
                assert isinstance(hp, subprocess.Popen)
                rc = hp.poll()
                if rc is None:
                    slot["respawn_at"] = None
                    continue
                if slot["respawn_at"] is None:
                    slot["respawn_at"] = now_w + 6.0
                    print(f"[RUN_DEMO] Host berhenti (exit={rc}); spawn ulang otomatis dalam 6 detik...")
                elif now_w >= float(slot["respawn_at"]):
                    cmd = slot["cmd"]
                    print(f"[RUN_DEMO] Menjalankan ulang host: {' '.join(cmd[1:])}")
                    new_hp = subprocess.Popen(cmd, cwd=ROOT_DIR, env=child_env)
                    slot["proc"] = new_hp
                    slot["respawn_at"] = None
                    procs.append(new_hp)
            time.sleep(0.2)
    finally:
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGTERM, old_term)
        _terminate_procs(procs)
        print("[RUN_DEMO] Semua proses dihentikan dengan bersih.")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Jalankan game + host MCP secara terpadu.")
    parser.add_argument("--provider", choices=("auto", "llm", "scripted"), default="auto")
    parser.add_argument("--port", type=int, default=int(os.environ.get("MCP_PORT", "8765")))
    parser.add_argument("--companions", dest="companions", action="store_true", default=True,
                        help="mode 2 asisten (Diki & Dipi LLM, desa HTN 0 LLM) [default]")
    parser.add_argument("--legacy", dest="companions", action="store_false",
                        help="pakai mode kontrak desa lama (farmer, miller, assistant)")
    args = parser.parse_args(argv)
    return run_demo(provider_arg=args.provider, port=args.port, companions=args.companions)


if __name__ == "__main__":
    sys.exit(main())

