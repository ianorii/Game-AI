"""
agents/mcp_adapter.py - Adaptor klien MCP StreamableHTTP -> schema function tool OpenAI.

Hanya bergantung pada `mcp` dan `httpx` (tanpa mengimpor modul game).
Mengirim header deklaratif `X-Agent-Label` di setiap request ke server MCP game.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import AsyncExitStack
from typing import Any, Dict, List, Optional

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client


def mcp_tools_to_openai(mcp_tools: List[Any]) -> List[Dict[str, Any]]:
    """Konversi daftar tool MCP (`mcp.types.Tool`) menjadi schema OpenAI `tools`."""
    out: List[Dict[str, Any]] = []
    for t in mcp_tools:
        params = getattr(t, "input_schema", None)
        if not isinstance(params, dict):
            params = getattr(t, "inputSchema", None)
        if not isinstance(params, dict):
            params = {"type": "object", "properties": {}}
        out.append({
            "type": "function",
            "function": {
                "name": str(getattr(t, "name", "")),
                "description": str(getattr(t, "description", "") or ""),
                "parameters": params,
            },
        })
    return out


class RoleMCPAdapter:
    """Mengelola koneksi sesi StreamableHTTP MCP untuk satu peran (`farmer` / `miller`)."""

    def __init__(self, endpoint_url: str, agent_label: str, timeout_sec: float = 15.0):
        self.endpoint_url = endpoint_url.strip()
        self.agent_label = (agent_label or "?")[:24]
        self.timeout_sec = float(timeout_sec)
        self._stack: Optional[AsyncExitStack] = None
        self._session: Optional[ClientSession] = None
        self.openai_tools: List[Dict[str, Any]] = []

    async def __aenter__(self) -> "RoleMCPAdapter":
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def connect(self) -> List[Dict[str, Any]]:
        """Buka transport StreamableHTTP + ClientSession, lalu muat list_tools."""
        await self.close()
        stack = AsyncExitStack()
        try:
            http_client = create_mcp_http_client(
                headers={"X-Agent-Label": self.agent_label},
                timeout=self.timeout_sec,
            )
            await stack.enter_async_context(http_client)
            read_s, write_s = await stack.enter_async_context(
                streamable_http_client(self.endpoint_url, http_client=http_client)
            )
            session = await stack.enter_async_context(ClientSession(read_s, write_s))
            await session.initialize()
            listed = await session.list_tools()
            self._stack = stack
            self._session = session
            self.openai_tools = mcp_tools_to_openai(listed.tools)
            return list(self.openai_tools)
        except Exception:
            await stack.aclose()
            raise

    async def close(self) -> None:
        if self._stack is not None:
            try:
                await asyncio.wait_for(self._stack.aclose(), timeout=2.0)
            except Exception:
                pass
            self._stack = None
            self._session = None

    async def call_tool_text(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> str:
        """Panggil tool MCP dan kembalikan string JSON hasil."""
        if self._session is None:
            raise RuntimeError("Sesi MCP belum terhubung.")
        res = await self._session.call_tool(name, arguments=arguments or {})
        parts: List[str] = []
        for item in getattr(res, "content", None) or ():
            txt = getattr(item, "text", None)
            if txt is not None:
                parts.append(str(txt))
        if parts:
            return "\n".join(parts)
        return json.dumps({"ok": not bool(getattr(res, "is_error", False)), "error": "empty_response"})

    async def get_state_json(self) -> Dict[str, Any]:
        """Panggil `get_state` dan parse JSON payload-nya."""
        raw = await self.call_tool_text("get_state", {})
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {"ok": False, "error": "invalid_json", "raw": raw[:200]}
        return data
