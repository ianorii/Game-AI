"""
src/mcp_bridge - Jembatan thread-safe antara engine game Sunnyside Isle dan agen eksternal.

Tahap M1: ContractManager deterministik + CommandQueue + SnapshotPublisher + 4 tool polos
(tanpa dependensi paket `mcp` maupun LLM client).
"""

from mcp_bridge.config import (
    BRIDGE_CONFIG,
    ALLOWED_RECIPIENTS,
    ROLE_DISPLAY_NAMES,
    ROLE_SKILLS,
    ROLE_TOOLS,
    VALID_STANCES,
    format_permissions_table,
)
from mcp_bridge.contract import ContractManager
from mcp_bridge.bridge import Command, CommandQueue, Executor, MCPBridge, SnapshotPublisher
from mcp_bridge.tools import (
    call_tool,
    get_active_bridge,
    set_active_bridge,
    tool_get_state,
    tool_post_message,
    tool_run_skill,
    tool_submit_price_stance,
)

__all__ = [
    "BRIDGE_CONFIG",
    "ALLOWED_RECIPIENTS",
    "ROLE_DISPLAY_NAMES",
    "ROLE_SKILLS",
    "ROLE_TOOLS",
    "VALID_STANCES",
    "format_permissions_table",
    "ContractManager",
    "Command",
    "CommandQueue",
    "Executor",
    "SnapshotPublisher",
    "MCPBridge",
    "call_tool",
    "get_active_bridge",
    "set_active_bridge",
    "tool_get_state",
    "tool_run_skill",
    "tool_post_message",
    "tool_submit_price_stance",
]
