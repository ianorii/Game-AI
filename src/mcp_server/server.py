"""
src/mcp_server/server.py - Server MCP nyata (mcp==2.3.0) di atas StreamableHTTP ASGI.

Hanya berkas ini (paket src/mcp_server) yang mengimpor `mcp`.
Menjalankan daemon thread dengan event loop uvicorn sendiri di 127.0.0.1:MCP_PORT (default 8765)
dan mengekspos endpoint terisolasi per peran:
  - /farmer
  - /miller
  - /assistant
Penjaga Toko tetap berbasis aturan di ContractManager dan tidak memiliki endpoint MCP.
"""

from __future__ import annotations

import asyncio
from collections import deque
from contextlib import AsyncExitStack, asynccontextmanager
import json
import socket
import threading
import time
from typing import Any, Deque, Dict, List, Optional

from mcp import types
from mcp.server.lowlevel.server import Server, ServerRequestContext
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp, StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.routing import Route
import uvicorn

from mcp_bridge import (
    BRIDGE_CONFIG,
    MCPBridge,
    ROLE_DISPLAY_NAMES,
    ROLE_SKILLS,
    tool_get_state,
    tool_post_message,
    tool_run_skill,
    tool_submit_price_stance,
)


WRITE_LIMIT_COUNT = 10
WRITE_LIMIT_WINDOW_SEC = 10.0

_ERROR_HINTS: Dict[str, str] = {
    "unknown_role": "Gunakan endpoint /farmer atau /miller yang sesuai.",
    "tool_not_allowed": "Panggil hanya salah satu dari 4 tool yang terdaftar pada endpoint ini.",
    "invalid_reason": "Isi parameter 'reason' pertama kali dengan kalimat singkat (maks 25 kata).",
    "skill_not_allowed": "Pilih nama skill sesuai enum 'name' milik peran ini.",
    "task_already_done": "Tugas batch ini sudah selesai; tunggu batch berikutnya atau submit stance jika belum.",
    "busy": "NPC masih menjalankan skill atau sibuk; tunggu lalu cek lagi lewat get_state.",
    "contract_not_active": "Kontrak belum berjalan atau sedang jeda antar batch; cek state lewat get_state.",
    "invalid_recipient": "Isi 'to' dengan nama NPC lain, 'ALL', atau 'PEMAIN'.",
    "invalid_message": "Isi 'content' tidak boleh kosong.",
    "message_too_long": "Perpendek 'content' hingga maksimal 140 karakter.",
    "invalid_intent": "Isi 'intent' dengan 'JAGA' atau 'BANTING', atau kosongkan.",
    "rate_limited": "Batas pesan batch (atau balasan per id perintah pemain) sudah tercapai.",
    "invalid_stance": "Pilih stance tepat 'JAGA' atau 'BANTING'.",
    "already_committed": "Kamu sudah mengirim stance pada batch ini; tunggu batch selesai.",
    "game_busy": "Loop utama game sedang sibuk; coba ulang beberapa saat lagi.",
    "too_many_calls": "Terlalu banyak tool tulis (>10 dalam 10 detik); baca get_state dan tunggu sebentar.",
    "already_claimed": "Tugas atau target sudah diklaim rekan pada order ini; cek orders/locks atau lanjutkan tugas lain.",
    "no_free_target": "Tidak ada goblin hidup yang bebas; semua sedang diklaim rekan atau tidak ada target.",
    "insufficient_coins": "Koin Hero tidak mencukupi untuk membeli item tersebut.",
}


def build_role_tool_schemas(role: str) -> List[Dict[str, Any]]:
    """Bangun definisi schema MCP terisolasi per peran (`farmer`, `miller`, `assistant`, `diki`, `dipi`)."""
    skills = list(ROLE_SKILLS.get(role, ()))
    max_words = int(BRIDGE_CONFIG["REASON_MAX_WORDS"])
    max_chars = int(BRIDGE_CONFIG["MSG_MAX_CHARS"])

    if role in ("diki", "dipi"):
        peer_name = ROLE_DISPLAY_NAMES["dipi" if role == "diki" else "diki"]
        return [
            {
                "name": "get_state",
                "description": (
                    "Baca snapshot state terkini asisten (self, peer, orders, locks, 5 goblins terdekat, "
                    "farm, world.coins, shop_catalog, messages, wake_request_id, seq)."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            },
            {
                "name": "run_skill",
                "description": (
                    "Jalankan salah satu dari 12 skill asisten (follow_player, stay_put, go_to, heal_player, buy_item, sell_item, hunt_goblin, harvest_farm, plant_crop, gather_resource, craft_key, craft_potion). "
                    "Server memakai lock & klaim per order_id untuk mencegah aksi ganda."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "reason": {
                            "type": "string",
                            "description": f"Alasan singkat keputusan (wajib pertama, maks {max_words} kata).",
                        },
                        "name": {
                            "type": "string",
                            "enum": skills,
                            "description": "Skill asisten yang sah.",
                        },
                        "item": {
                            "type": "string",
                            "description": "Untuk buy_item: ID item dari world.shop_catalog (mis. 'Potion Ekstra', 'seeds_radish').",
                        },
                        "item_id": {
                            "type": "string",
                            "description": "Alias dari 'item' untuk buy_item.",
                        },
                        "qty": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 5,
                            "description": "Jumlah item untuk buy_item (1..5).",
                        },
                        "count": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 5,
                            "description": "Alias dari 'qty' untuk buy_item (1..5).",
                        },
                        "target_id": {
                            "type": "string",
                            "description": "Opsional untuk hunt_goblin: ID goblin bebas dari daftar goblins (mis. 'g0').",
                        },
                        "target": {
                            "type": "string",
                            "enum": ["nearest", "elite"],
                            "description": "Opsional preferensi target hunt_goblin bila target_id kosong.",
                        },
                        "plot_id": {
                            "type": "integer",
                            "description": "Opsional ID petak ladang untuk harvest_farm.",
                        },
                        "resource": {
                            "type": "string",
                            "enum": ["auto", "wood", "rock", "fish", "egg", "milk"],
                            "description": "Untuk gather_resource: jenis sumber daya (kayu/batu/ikan/telur/susu, atau auto).",
                        },
                        "crop": {
                            "type": "string",
                            "enum": ["auto", "radish", "wheat"],
                            "description": "Untuk plant_crop: jenis tanaman yang ditanam (radish/wheat/auto).",
                        },
                        "location": {
                            "type": "string",
                            "description": "Untuk go_to: tujuan di peta (workshop/bengkel, shop/toko, farm/ladang, windmill, gate, boss, bed, spawn, forest_wood, quarry_rock, river_fishing, chicken_coop, cow_pasture).",
                        },
                        "order_id": {
                            "type": "integer",
                            "description": "Opsional ID order PEMAIN terkait.",
                        },
                    },
                    "required": ["reason", "name"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "post_message",
                "description": (
                    "Kirim pesan ke rekan asisten, PEMAIN, atau ALL. Gunakan intent='REQUEST' hanya jika "
                    "perlu membangunkan rekan agar menindaklanjuti; gunakan 'INFO' untuk laporan biasa."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "reason": {
                            "type": "string",
                            "description": f"Alasan singkat pesan (wajib pertama, maks {max_words} kata).",
                        },
                        "to": {
                            "type": "string",
                            "enum": [peer_name, "rekan", "PEMAIN", "ALL"],
                            "description": f"Tujuan pesan ({peer_name}/rekan, PEMAIN, atau ALL).",
                        },
                        "content": {
                            "type": "string",
                            "maxLength": max_chars,
                            "description": f"Isi pesan singkat (maks {max_chars} karakter).",
                        },
                        "intent": {
                            "type": "string",
                            "enum": ["INFO", "REQUEST"],
                            "description": "INFO (tidak membangunkan LLM rekan) atau REQUEST (membangunkan rekan).",
                        },
                        "reply_to": {
                            "type": "integer",
                            "description": "Opsional ID order PEMAIN saat to='PEMAIN'.",
                        },
                    },
                    "required": ["reason", "to", "content"],
                    "additionalProperties": False,
                },
            },
        ]

    if role == "assistant":
        return [
            {
                "name": "get_state",
                "description": (
                    "Baca snapshot state terkini asisten (self.status, last_task_result, world.coins, "
                    "world.inventory, world.shop_catalog, world.alive_goblins, player_orders, messages)."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            },
            {
                "name": "run_skill",
                "description": (
                    "Jalankan aksi fisik asisten untuk membantu PEMAIN: follow_player (kawal hero), "
                    "buy_item (beli item dari world.shop_catalog ke inventori), hunt_goblin (kejar & "
                    "lawan goblin), atau harvest_farm (panen/siram ladang)."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "reason": {
                            "type": "string",
                            "description": f"Alasan singkat keputusan (wajib, maks {max_words} kata).",
                        },
                        "name": {
                            "type": "string",
                            "enum": skills,
                            "description": "Skill asisten sah.",
                        },
                        "item_id": {
                            "type": "string",
                            "description": "Wajib jika name='buy_item': ID item dari world.shop_catalog (mis. 'Potion Ekstra', 'Belati Cepat', 'Besi', 'seeds_radish').",
                        },
                        "count": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 5,
                            "description": "Opsional jumlah beli untuk buy_item (default 1).",
                        },
                        "target": {
                            "type": "string",
                            "enum": ["nearest", "elite"],
                            "description": "Opsional preferensi target untuk hunt_goblin.",
                        },
                    },
                    "required": ["reason", "name"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "post_message",
                "description": "Laporkan hasil atau status tugas ke PEMAIN atau kirim info ke warga desa.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "reason": {
                            "type": "string",
                            "description": f"Alasan singkat mengirim pesan (wajib, maks {max_words} kata).",
                        },
                        "to": {
                            "type": "string",
                            "enum": ["PEMAIN", "Pak Tani", "Kang Penggiling", "Penjaga Toko", "ALL"],
                            "description": "Tujuan pesan (utamakan PEMAIN saat melaporkan hasil perintah).",
                        },
                        "content": {
                            "type": "string",
                            "maxLength": max_chars,
                            "description": f"Isi laporan singkat (maks {max_chars} karakter).",
                        },
                        "reply_to": {
                            "type": "integer",
                            "description": "Opsional ID perintah PEMAIN yang dibalas.",
                        },
                    },
                    "required": ["reason", "to", "content"],
                    "additionalProperties": False,
                },
            },
        ]

    other_name = ROLE_DISPLAY_NAMES["miller"] if role == "farmer" else ROLE_DISPLAY_NAMES["farmer"]
    recipient_enum = [other_name, "Penjaga Toko", "ALL", "PEMAIN"]

    return [
        {
            "name": "get_state",
            "description": (
                "Baca snapshot state terkini (seq, self, kontrak, tugas, price_game tanpa bocoran "
                "stance lawan, harga toko, player_orders, dan 5 messages terakhir). Panggil sebelum "
                "bertindak; tidak dibatasi antrean."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
        {
            "name": "run_skill",
            "description": (
                "Mulai mengeksekusi skill HTN fisik milik peran ini. HANYA memulai skill (mengembalikan "
                "accepted segera); pantau selesainya lewat get_state. Galat: busy, skill_not_allowed, "
                "task_already_done, contract_not_active."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": f"Alasan singkat keputusan (wajib, maks {max_words} kata).",
                    },
                    "name": {
                        "type": "string",
                        "enum": skills,
                        "description": f"Skill HTN sah untuk peran {role}.",
                    },
                },
                "required": ["reason", "name"],
                "additionalProperties": False,
            },
        },
        {
            "name": "post_message",
            "description": (
                "Kirim pesan ke MessageBoard dan tampilkan balon ucapan NPC. Pakai intent opsional "
                "saat berjanji/mengumumkan strategi harga. Balasan ke PEMAIN tidak memakan jatah "
                "MAX_MSG_PER_BATCH (maks 1 per perintah). Galat: rate_limited, message_too_long."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": f"Alasan singkat mengirim pesan (wajib, maks {max_words} kata).",
                    },
                    "to": {
                        "type": "string",
                        "enum": recipient_enum,
                        "description": "Tujuan pesan: nama NPC lain, ALL, atau PEMAIN.",
                    },
                    "content": {
                        "type": "string",
                        "maxLength": max_chars,
                        "description": f"Isi pesan singkat (maks {max_chars} karakter).",
                    },
                    "intent": {
                        "type": "string",
                        "enum": ["JAGA", "BANTING"],
                        "description": "Opsional: klaim strategi harga untuk batch berjalan.",
                    },
                },
                "required": ["reason", "to", "content"],
                "additionalProperties": False,
            },
        },
        {
            "name": "submit_price_stance",
            "description": (
                "Komit stance harga tersembunyi (commit-reveal) untuk batch berjalan. Hanya sekali "
                "per batch dan tidak dapat dibatalkan. Galat: already_committed, contract_not_active."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": f"Alasan singkat pilihan strategi harga (wajib, maks {max_words} kata).",
                    },
                    "stance": {
                        "type": "string",
                        "enum": ["JAGA", "BANTING"],
                        "description": "Pilihan strategi Prisoner's Dilemma: JAGA atau BANTING.",
                    },
                },
                "required": ["reason", "stance"],
                "additionalProperties": False,
            },
        },
    ]


class _WriteRateLimiter:
    """Pelindung runaway per peran: maksimal 10 panggilan tulis dalam 10 detik wall."""

    def __init__(self, max_calls: int = WRITE_LIMIT_COUNT, window_sec: float = WRITE_LIMIT_WINDOW_SEC):
        self.max_calls = max_calls
        self.window_sec = window_sec
        self._lock = threading.Lock()
        self._stamps: Dict[str, Deque[float]] = {}

    def allow(self, role: str) -> bool:
        now = time.monotonic()
        with self._lock:
            dq = self._stamps.setdefault(role, deque())
            while dq and (now - dq[0]) > self.window_sec:
                dq.popleft()
            if len(dq) >= self.max_calls:
                return False
            dq.append(now)
            return True


def _with_error_hint(res: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(res)
    if not out.get("ok", False):
        err_type = str(out.get("error_type") or "")
        out.setdefault("hint", _ERROR_HINTS.get(err_type, "Periksa parameter lalu cek get_state."))
    return out


def _create_role_lowlevel_server(role: str, bridge: MCPBridge, limiter: _WriteRateLimiter) -> Server[Any]:
    schemas = build_role_tool_schemas(role)
    mcp_tools = [
        types.Tool(
            name=s["name"],
            description=s["description"],
            input_schema=s["inputSchema"],
        )
        for s in schemas
    ]
    write_dispatch = {
        "run_skill": tool_run_skill,
        "post_message": tool_post_message,
        "submit_price_stance": tool_submit_price_stance,
    }

    async def on_list_tools(
        ctx: ServerRequestContext[Any],
        params: Optional[types.PaginatedRequestParams],
    ) -> types.ListToolsResult:
        bridge.touch_role(role)
        return types.ListToolsResult(tools=mcp_tools)

    async def on_call_tool(
        ctx: ServerRequestContext[Any],
        params: types.CallToolRequestParams,
    ) -> types.CallToolResult:
        bridge.touch_role(role)
        tool_name = params.name
        # Klien TIDAK dipercaya menentukan peran: salin args & buang field 'role' jika ada
        raw_args = dict(params.arguments or {})
        raw_args.pop("role", None)

        if tool_name == "get_state":
            try:
                res = await asyncio.to_thread(tool_get_state, role, raw_args, bridge=bridge)
            except Exception as exc:
                res = {"ok": False, "error": str(exc), "error_type": "internal_error"}
            payload = _with_error_hint(res)
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
                is_error=not bool(payload.get("ok", False)),
            )

        fn = write_dispatch.get(tool_name)
        if fn is None:
            res = {"ok": False, "error": f"Tool '{tool_name}' tidak tersedia untuk peran '{role}'.", "error_type": "tool_not_allowed"}
            bridge.contract.record_log(role, tool_name, str(raw_args.get("reason", ""))[:60], False, "tool_not_allowed")
            payload = _with_error_hint(res)
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
                is_error=True,
            )

        if not limiter.allow(role):
            reason = str(raw_args.get("reason", "")).strip() or "(rate-limited)"
            bridge.contract.record_log(role, tool_name, reason[:60], False, "too_many_calls")
            payload = _with_error_hint({
                "ok": False,
                "error": f"Batas {WRITE_LIMIT_COUNT} panggilan tulis per {int(WRITE_LIMIT_WINDOW_SEC)} detik terlampaui.",
                "error_type": "too_many_calls",
            })
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
                is_error=True,
            )

        try:
            res = await asyncio.to_thread(fn, role, raw_args, bridge=bridge)
        except Exception as exc:
            res = {"ok": False, "error": str(exc), "error_type": "internal_error"}
        payload = _with_error_hint(res)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
            is_error=not bool(payload.get("ok", False)),
        )

    return Server(
        name=f"sunnyside-{role}",
        version="0.1.0",
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


class _RoleHeaderASGIWrapper:
    """Middleware ASGI ringan untuk mencatat `X-Agent-Label` dan aktivitas per peran."""

    def __init__(self, asgi_app: Any, role: str, bridge: MCPBridge):
        self.asgi_app = asgi_app
        self.role = role
        self.bridge = bridge

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            label: Optional[str] = None
            for k, v in scope.get("headers") or ():
                if k.lower() == b"x-agent-label":
                    label = v.decode("utf-8", errors="replace").strip()
                    break
            self.bridge.touch_role(self.role)
            self.bridge.set_agent_label(self.role, label)
        await self.asgi_app(scope, receive, send)


class MCPGameServer:
    """Daemon StreamableHTTP ASGI host untuk peran MCP (127.0.0.1 saja)."""

    def __init__(self, bridge: MCPBridge, host: str = "127.0.0.1", port: int = 8765):
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError(f"MCPGameServer hanya boleh bind localhost, bukan '{host}'.")
        self.bridge = bridge
        self.host = host
        self.requested_port = int(port)
        self.port: int = int(port)
        self._limiter = _WriteRateLimiter()
        self.companions_mode: bool = bool(getattr(bridge.contract, "is_companions_mode", False))

        sec_settings = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"],
            allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"],
        )
        roles = ("diki", "dipi") if self.companions_mode else ("farmer", "miller", "assistant")
        self._role_servers: Dict[str, Server[Any]] = {}
        self._session_managers: Dict[str, StreamableHTTPSessionManager] = {}
        for r in roles:
            srv = _create_role_lowlevel_server(r, bridge, self._limiter)
            self._role_servers[r] = srv
            self._session_managers[r] = StreamableHTTPSessionManager(
                app=srv,
                json_response=True,
                stateless=False,
                security_settings=sec_settings,
            )

        self.farmer_server = self._role_servers.get("farmer")
        self.miller_server = self._role_servers.get("miller")
        self.assistant_server = self._role_servers.get("assistant")
        self.diki_server = self._role_servers.get("diki")
        self.dipi_server = self._role_servers.get("dipi")
        self.app = self._build_asgi_app()

        self._uvicorn_server: Optional[uvicorn.Server] = None
        self._thread: Optional[threading.Thread] = None
        self._sock: Optional[socket.socket] = None
        self._ready_event = threading.Event()
        self._startup_error: Optional[BaseException] = None

    def _build_asgi_app(self) -> Starlette:
        @asynccontextmanager
        async def lifespan(app: Starlette):
            async with AsyncExitStack() as stack:
                for sm in self._session_managers.values():
                    await stack.enter_async_context(sm.run())
                yield

        routes = [
            Route(
                f"/{r}",
                endpoint=_RoleHeaderASGIWrapper(StreamableHTTPASGIApp(sm), r, self.bridge),
            )
            for r, sm in self._session_managers.items()
        ]
        return Starlette(routes=routes, lifespan=lifespan)

    def endpoint_url(self, role: str) -> str:
        if role not in self._role_servers:
            raise ValueError(f"Tidak ada endpoint untuk peran '{role}'.")
        return f"http://{self.host}:{self.port}/{role}"

    def start(self, wait_timeout: float = 5.0) -> "MCPGameServer":
        if self._thread is not None and self._thread.is_alive():
            return self

        self._ready_event.clear()
        self._startup_error = None

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.requested_port))
        sock.listen(128)
        sock.setblocking(False)
        self._sock = sock
        self.port = int(sock.getsockname()[1])

        cfg = uvicorn.Config(
            self.app,
            host=self.host,
            port=self.port,
            log_level="warning",
            access_log=False,
            lifespan="on",
            timeout_graceful_shutdown=0.3,
        )
        self._uvicorn_server = uvicorn.Server(cfg)

        def _runner():
            try:
                asyncio.run(self._serve_async(sock))
            except BaseException as exc:
                self._startup_error = exc
                self._ready_event.set()

        self._thread = threading.Thread(target=_runner, name="mcp-game-server", daemon=True)
        self._thread.start()

        if not self._ready_event.wait(timeout=wait_timeout):
            raise TimeoutError("MCPGameServer gagal siap sebelum timeout.")
        if self._startup_error is not None:
            raise RuntimeError(f"MCPGameServer gagal start: {self._startup_error}") from self._startup_error
        return self

    async def _serve_async(self, sock: socket.socket):
        assert self._uvicorn_server is not None
        # Polling singkat di task terpisah sampai uvicorn menandai started=True
        async def _signal_ready():
            while not self._uvicorn_server.started and not self._uvicorn_server.should_exit:
                await asyncio.sleep(0.01)
            self._ready_event.set()

        watcher = asyncio.create_task(_signal_ready())
        try:
            await self._uvicorn_server.serve(sockets=[sock])
        finally:
            if not watcher.done():
                watcher.cancel()

    def stop(self, timeout: float = 2.0):
        """Hentikan server dengan bersih tanpa menggantung meski klien masih terhubung."""
        if self._uvicorn_server is not None:
            self._uvicorn_server.should_exit = True
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
            if self._thread.is_alive() and self._uvicorn_server is not None:
                self._uvicorn_server.force_exit = True
                self._thread.join(timeout=1.0)
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

