"""
tools/dump_mcp_schema.py - Mengekspor skema JSON tool MCP nyata dari server yang berjalan ke docs/mcp_tools_schema.json.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from planning.htn import HTNNPCAgent, ShopkeeperNPC, WorldClock, parse_htn_file
from world_state import WorldState
from mcp_bridge import ContractManager, MCPBridge
from mcp_server import MCPGameServer


async def _fetch_role_schema(url: str):
    async with streamable_http_client(url) as (rs, ws_s):
        async with ClientSession(rs, ws_s) as sess:
            await sess.initialize()
            listed = await sess.list_tools()
            return [
                {
                    "name": t.name,
                    "description": t.description,
                    "inputSchema": t.input_schema,
                }
                for t in listed.tools
            ]


def dump_schemas(out_path: str = os.path.join(ROOT, "docs", "mcp_tools_schema.json")) -> dict:
    pygame.init()
    domain = parse_htn_file(os.path.join(ROOT, "data", "planning", "npc.htn"))
    ws = WorldState()
    clock = WorldClock()
    farmer = HTNNPCAgent("Pak Tani", "farmer", "farm", domain, ws, hair_style="curly")
    miller = HTNNPCAgent("Kang Penggiling", "miller", "windmill", domain, ws, hair_style="mop")
    shopkeeper = ShopkeeperNPC("Penjaga Toko", pos=(1600, 944), hair_style="bowlhair")
    contract = ContractManager(farmer, miller, shopkeeper, ws, clock)
    bridge = MCPBridge(contract)
    srv = MCPGameServer(bridge, port=0).start()
    try:
        async def _collect():
            farmer_tools = await _fetch_role_schema(srv.endpoint_url("farmer"))
            miller_tools = await _fetch_role_schema(srv.endpoint_url("miller"))
            return {"farmer": farmer_tools, "miller": miller_tools}

        schemas = asyncio.run(_collect())
    finally:
        srv.stop()

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(schemas, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return schemas


if __name__ == "__main__":
    data = dump_schemas()
    print("Wrote docs/mcp_tools_schema.json:", {k: [t["name"] for t in v] for k, v in data.items()})

