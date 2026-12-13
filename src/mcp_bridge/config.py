"""
src/mcp_bridge/config.py - Konstanta tunggal dan tabel izin peran untuk MCP Bridge M1.
"""

from typing import Any, Dict, FrozenSet, Tuple


BRIDGE_CONFIG: Dict[str, Any] = {
    "BATCHES": 3,
    "FALLBACK_AFTER": 20.0,       # sim-s: jalankan skill fallback jika task masih OPEN & NPC IDLE
    "BATCH_HARD_DEADLINE": 90.0,  # sim-s: eskalasi & tutup batch bila melewati batas ini
    "STANCE_DEADLINE": 30.0,      # sim-s: auto-commit JAGA bila belum submit stance
    "BATCH_GAP": 3.0,             # sim-s: jeda antar batch sebelum batch berikutnya dibuka
    "MAX_MSG_PER_BATCH": 2,       # kuota post_message per peran per batch
    "MSG_MAX_CHARS": 140,         # panjang maksimal content post_message
    "REASON_MAX_WORDS": 25,       # batas potong kata argumen reason pada tool tulis
    "CMD_TIMEOUT": 3.0,           # wall-s: batas tunggu future Executor -> error game_busy
    "MAX_CMDS_PER_FRAME": 8,      # maksimal perintah dipompa dari queue per frame
    "SNAPSHOT_INTERVAL": 0.25,    # sim-s: interval publikasi snapshot immutable
    "LOG_RING": 50,               # kapasitas ring buffer log tool-call
    "PLAYER_CHAT_COOLDOWN": 2.0,  # wall-s: jeda minimal antar pesan PEMAIN
    "PLAYER_CHAT_MAX_UNREAD": 3,  # maks pesan belum dibaca per agen target
    "MAX_PEER_MSGS_PER_ORDER": 2, # maks pesan antar-asisten per order
    "OFFLINE_REPLY_DELAY": 3.0,   # wall-s: jeda sebelum balasan templat offline muncul
    "LIVENESS_TIMEOUT_SEC": 10.0, # wall-s: batas toleransi ping get_state sebelum host dianggap mati
}

COMPANION_ROLES: Tuple[str, ...] = ("diki", "dipi")

ROLE_DISPLAY_NAMES: Dict[str, str] = {
    "farmer": "Pak Tani",
    "miller": "Kang Penggiling",
    "shopkeeper": "Penjaga Toko",
    "assistant": "Asisten",
    "diki": "Diki",
    "dipi": "Dipi",
}

ROLE_TOOLS: Dict[str, Tuple[str, ...]] = {
    "farmer": ("get_state", "run_skill", "post_message", "submit_price_stance"),
    "miller": ("get_state", "run_skill", "post_message", "submit_price_stance"),
    "shopkeeper": ("get_state",),
    "assistant": ("get_state", "run_skill", "post_message"),
    "diki": ("get_state", "run_skill", "post_message"),
    "dipi": ("get_state", "run_skill", "post_message"),
}

ROLE_SKILLS: Dict[str, Tuple[str, ...]] = {
    "farmer": ("manage_farm", "care_animals"),
    "miller": ("mill_cycle",),
    "shopkeeper": (),
    "assistant": ("follow_player", "buy_item", "hunt_goblin", "harvest_farm"),
    "diki": ("follow_player", "stay_put", "go_to", "heal_player", "buy_item", "sell_item", "hunt_goblin", "harvest_farm", "plant_crop", "gather_resource", "craft_key", "craft_potion"),
    "dipi": ("follow_player", "stay_put", "go_to", "heal_player", "buy_item", "sell_item", "hunt_goblin", "harvest_farm", "plant_crop", "gather_resource", "craft_key", "craft_potion"),
}

VALID_STANCES: FrozenSet[str] = frozenset({"JAGA", "BANTING"})
VALID_COMPANION_INTENTS: FrozenSet[str] = frozenset({"INFO", "REQUEST"})
ALLOWED_RECIPIENTS: FrozenSet[str] = frozenset({
    "Pak Tani", "Kang Penggiling", "Penjaga Toko", "Asisten", "Diki", "Dipi", "rekan", "ALL", "PEMAIN",
})


def format_permissions_table(include_companions: bool = False) -> str:
    """Cetak tabel izin tool dan skill per peran langsung dari konfigurasi kode."""
    lines = ["role       | tools                                                        | skills"]
    lines.append("-" * 92)
    roles = ("diki", "dipi") if include_companions else ("farmer", "miller", "shopkeeper", "assistant")
    for role in roles:
        tools_str = ", ".join(ROLE_TOOLS[role])
        skills_str = ", ".join(ROLE_SKILLS[role]) or "-"
        lines.append(f"{role:<10} | {tools_str:<60} | {skills_str}")
    return "\n".join(lines)

