"""
src/mcp_server - Paket server MCP StreamableHTTP untuk ekspos tool Game Desa Sunnyside.
Hanya modul di dalam paket ini yang mengimpor SDK `mcp`.
"""

from mcp_server.server import MCPGameServer, build_role_tool_schemas

__all__ = ["MCPGameServer", "build_role_tool_schemas"]

