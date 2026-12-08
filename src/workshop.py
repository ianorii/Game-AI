"""
workshop.py - Antarmuka Visual Bengkel Tempa & Perlengkapan (Workshop UI).
Menyediakan modal interaktif untuk:
1. Pasang Perlengkapan Tempur (Equip Loadout: Pedang & Zirah)
2. Tempa Kunci Segel Bos (1 Kayu + 1 Batu)
3. Racik Health Potion (1 Lobak + 1 Botol Kosong)
"""
from typing import Optional, Tuple, Dict, Any
import pygame
import config
from asset_catalog import get_asset_catalog
import world_actions


class WorkshopUI:
    """Modal UI interaktif Bengkel Tempa & Perlengkapan."""

    def __init__(self):
        self.is_open: bool = False
        self.status_msg: str = "Pilih aksi yang ingin dilakukan di bengkel."
        self.status_color: Tuple[int, int, int] = config.CYAN

        from ui.theme import get_theme_fonts

        fonts = get_theme_fonts()
        self.font_title = fonts["panel_title"]
        self.font_card_title = fonts["card_title"]
        self.font_body = fonts["body"]
        self.font_xs = fonts["label"]
        self.font_btn = fonts["label_bold"]

        # Geometri Modal Ukuran 640 x 460 (Center 1024x768)
        self.modal_rect = pygame.Rect((1024 - 640) // 2, (768 - 460) // 2, 640, 460)
        self.close_btn_rect = pygame.Rect(self.modal_rect.right - 36, self.modal_rect.y + 16, 22, 22)

        # 3 Card Aksi
        self.card_gear_rect = pygame.Rect(self.modal_rect.x + 20, self.modal_rect.y + 68, self.modal_rect.width - 40, 100)
        self.card_key_rect = pygame.Rect(self.modal_rect.x + 20, self.modal_rect.y + 180, self.modal_rect.width - 40, 100)
        self.card_potion_rect = pygame.Rect(self.modal_rect.x + 20, self.modal_rect.y + 292, self.modal_rect.width - 40, 100)

        # Tombol Aksi per Card
        self.btn_gear_rect = pygame.Rect(self.card_gear_rect.right - 146, self.card_gear_rect.y + 32, 130, 36)
        self.btn_key_rect = pygame.Rect(self.card_key_rect.right - 146, self.card_key_rect.y + 32, 130, 36)
        self.btn_potion_rect = pygame.Rect(self.card_potion_rect.right - 146, self.card_potion_rect.y + 32, 130, 36)

    @property
    def visible(self) -> bool:
        return self.is_open

    def open(self):
        self.is_open = True
        self.status_msg = "Pilih aksi yang ingin dilakukan di bengkel."
        self.status_color = config.CYAN

    def close(self):
        self.is_open = False

    def toggle(self):
        if self.is_open:
            self.close()
        else:
            self.open()

    def equip_best_gear(self, world_state: Any) -> Tuple[bool, str]:
        """Memasang perlengkapan tempur terbaik yang dimiliki hero di tas."""
        inv = getattr(world_state, "inventory", None)
        if not inv:
            return False, "Inventori tidak ditemukan!"

        # Prioritas Senjata
        weapon_priority = ["Tongkat Api", "Kapak Berat", "Belati Cepat", "Pedang Biasa"]
        selected_weapon = None
        for w in weapon_priority:
            if inv.has_item(w, 1):
                selected_weapon = w
                break
        if not selected_weapon:
            selected_weapon = "Pedang Biasa"
            inv.add_item("Pedang Biasa", 1)

        # Prioritas Zirah
        armor_priority = ["Besi", "Kulit", "Kain"]
        selected_armor = None
        for a in armor_priority:
            if inv.has_item(a, 1):
                selected_armor = a
                break
        if not selected_armor:
            selected_armor = "Kain"
            inv.add_item("Kain", 1)

        loadout = {
            "weapon": selected_weapon,
            "armor": selected_armor,
            "shield": None,
            "accessory": None
        }

        res = world_actions.equip_loadout(world_state, loadout)
        if res.success:
            pddl_map = {
                "Pedang Biasa": "sword_basic", "Belati Cepat": "weapon_dagger",
                "Kapak Berat": "weapon_axe", "Tongkat Api": "fire_staff",
                "Kain": "cloth_armor", "Kulit": "armor_leather", "Besi": "armor_iron"
            }
            world_state.equipped_weapon = pddl_map.get(selected_weapon, "sword_basic")
            world_state.equipped_armor = pddl_map.get(selected_armor, "cloth_armor")
            world_state.equipped_ok = True
            return True, f"Loadout berhasil dipasang: {selected_weapon} & {selected_armor}!"
        return False, res.message

    def handle_event(self, event: pygame.event.Event, world_state: Any) -> Tuple[bool, Optional[str]]:
        """
        Menangani interaksi keyboard dan mouse pada jendela bengkel.
        Mengembalikan (handled, log_message).
        """
        if not self.is_open:
            return False, None

        if event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_ESCAPE, pygame.K_e):
                self.close()
                return True, None
            elif event.key == pygame.K_1:
                ok, msg = self.equip_best_gear(world_state)
                self.status_msg = msg
                self.status_color = config.GREEN if ok else config.RED
                return True, msg
            elif event.key == pygame.K_2:
                res = world_actions.craft_key(world_state)
                self.status_msg = res.message
                self.status_color = config.GREEN if res.success else config.YELLOW
                return True, res.message
            elif event.key == pygame.K_3:
                res = world_actions.craft_potion(world_state)
                self.status_msg = res.message
                self.status_color = config.GREEN if res.success else config.YELLOW
                return True, res.message

        elif event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 1:
                mx, my = event.pos
                if self.close_btn_rect.collidepoint(mx, my):
                    self.close()
                    return True, None

                # Klik Pasang Gear
                if self.btn_gear_rect.collidepoint(mx, my):
                    ok, msg = self.equip_best_gear(world_state)
                    self.status_msg = msg
                    self.status_color = config.GREEN if ok else config.RED
                    return True, msg

                # Klik Tempa Kunci
                if self.btn_key_rect.collidepoint(mx, my):
                    res = world_actions.craft_key(world_state)
                    self.status_msg = res.message
                    self.status_color = config.GREEN if res.success else config.YELLOW
                    return True, res.message

                # Klik Racik Potion
                if self.btn_potion_rect.collidepoint(mx, my):
                    res = world_actions.craft_potion(world_state)
                    self.status_msg = res.message
                    self.status_color = config.GREEN if res.success else config.YELLOW
                    return True, res.message

        return True, None

    def draw(self, screen: pygame.Surface, world_state: Any):
        """Merender jendela modal bengkel tempa dan crafting dengan LiteUI 9-slice."""
        if not self.is_open:
            return
        from ui.kit import draw_panel_9slice, draw_slot, get_ui_kit
        from ui.theme import (
            ACCENT_BLUE,
            ACCENT_GREEN,
            ACCENT_RED,
            TEXT_GOLD_ON_DARK,
            TEXT_LIGHT,
            TEXT_MUTED_DARK,
            TEXT_PRIMARY,
            TEXT_SECONDARY,
        )

        kit = get_ui_kit()
        ink_dark = TEXT_PRIMARY
        ink_sub = TEXT_SECONDARY
        ink_green = ACCENT_GREEN
        ink_red = ACCENT_RED
        ink_warn = (146, 64, 14)

        inv = getattr(world_state, "inventory", None)
        equipped = getattr(inv, "equipped", {}) if inv else {}
        is_equipped = bool(equipped.get("weapon") or getattr(world_state, "equipped_ok", False))
        curr_weapon = equipped.get("weapon") or "Pedang Biasa"
        curr_armor = equipped.get("armor") or "Kain"

        # Dimmer background
        dimmer = pygame.Surface((1024, 768), pygame.SRCALPHA)
        dimmer.fill((0, 0, 0, 160))
        screen.blit(dimmer, (0, 0))

        # Panel Utama & Header Bar LiteUI
        draw_panel_9slice(screen, self.modal_rect, "Panel.png", scale=2, kit=kit)
        hdr_r = pygame.Rect(self.modal_rect.x + 16, self.modal_rect.y + 12, self.modal_rect.w - 32, 48)
        draw_panel_9slice(screen, hdr_r, "Title Panel 2.png", scale=1, kit=kit)

        title_txt = self.font_title.render("BENGKEL TEMPA & PERLENGKAPAN", True, TEXT_GOLD_ON_DARK)
        screen.blit(title_txt, (hdr_r.x + 12, hdr_r.y + 5))
        sub_txt = self.font_xs.render("Tempa Kunci Segel, Racik Ramuan, & Pasang Perlengkapan Tempur", True, TEXT_LIGHT)
        screen.blit(sub_txt, (hdr_r.x + 12, hdr_r.y + 26))

        # Close [X] Button
        draw_panel_9slice(screen, self.close_btn_rect, "Red Desc Frame.png", scale=1, kit=kit)
        x_surf = self.font_btn.render("X", True, ink_red)
        screen.blit(x_surf, x_surf.get_rect(center=self.close_btn_rect.center))

        # Koin Hero di header
        coins = getattr(world_state, "coins", 0)
        coin_icon = get_asset_catalog().get_generated_icon("coin", scale=1)
        cx = self.close_btn_rect.left - 125
        cy = hdr_r.y + 8
        screen.blit(coin_icon, (cx, cy))
        screen.blit(self.font_body.render(f": {coins} Koin", True, TEXT_GOLD_ON_DARK), (cx + 20, hdr_r.y + 7))

        # ======================================================================
        # CARD 1: PASANG PERLENGKAPAN TEMPUR (GEAR)
        # ======================================================================
        draw_panel_9slice(screen, self.card_gear_rect, "Tooltips Panel.png", scale=1, kit=kit)
        sw_icon = get_asset_catalog().get_generated_icon("sword", scale=1)
        draw_slot(screen, pygame.Rect(self.card_gear_rect.x + 10, self.card_gear_rect.y + 14, 28, 28), icon=sw_icon, scale=1, kit=kit)
        screen.blit(self.font_card_title.render("[1] Pasang Gear (Loadout Tempur)", True, ink_dark), (self.card_gear_rect.x + 44, self.card_gear_rect.y + 12))

        if is_equipped:
            eq_desc = f"Terpasang: {curr_weapon} (Senjata) + {curr_armor} (Zirah)"
            eq_col = ink_green
        else:
            eq_desc = f"Tersedia di Tas: {curr_weapon} & {curr_armor} (Belum Terpasang)"
            eq_col = ink_warn
        screen.blit(self.font_body.render(eq_desc, True, eq_col), (self.card_gear_rect.x + 44, self.card_gear_rect.y + 36))
        screen.blit(self.font_xs.render("Wajib dipasang sebelum ekspedisi tempur menghadapi boss", True, ink_sub), (self.card_gear_rect.x + 44, self.card_gear_rect.y + 60))

        btn_g_txt = "[PASANG ULANG]" if is_equipped else "[PASANG GEAR]"
        draw_panel_9slice(screen, self.btn_gear_rect, "Big Wood 2 Btn.png", scale=1, kit=kit)
        bg_t = self.font_btn.render(btn_g_txt, True, ink_green if is_equipped else ACCENT_BLUE)
        screen.blit(bg_t, bg_t.get_rect(center=self.btn_gear_rect.center))

        # ======================================================================
        # CARD 2: TEMPA KUNCI SEGEL BOS
        # ======================================================================
        wood_c = inv.get_item_count("wood") if inv else 0
        rock_c = inv.get_item_count("rock") if inv else 0
        has_key = inv.has_item("key", 1) or inv.has_item("gate_key", 1) if inv else False
        gate_open = getattr(getattr(world_state, "gate", None), "is_open", False)
        can_craft_key = (wood_c >= 1 and rock_c >= 1 and not has_key and not gate_open)

        draw_panel_9slice(screen, self.card_key_rect, "Tooltips Panel.png", scale=1, kit=kit)
        hm_icon = get_asset_catalog().get_generated_icon("hammer", scale=1)
        draw_slot(screen, pygame.Rect(self.card_key_rect.x + 10, self.card_key_rect.y + 14, 28, 28), icon=hm_icon, scale=1, kit=kit)
        screen.blit(self.font_card_title.render("[2] Tempa Kunci Segel Bos", True, ink_dark), (self.card_key_rect.x + 44, self.card_key_rect.y + 12))

        if has_key or gate_open:
            k_desc = "Kunci Segel sudah siap / Gerbang Reruntuhan telah terbuka!"
            k_col = ink_green
        else:
            k_desc = f"Bahan: 1x Kayu ({wood_c}/1) + 1x Batu ({rock_c}/1)"
            k_col = ink_green if (wood_c >= 1 and rock_c >= 1) else ink_red
        screen.blit(self.font_body.render(k_desc, True, k_col), (self.card_key_rect.x + 44, self.card_key_rect.y + 36))
        screen.blit(self.font_xs.render("Dibutuhkan untuk membuka gerbang batu Reruntuhan Obsidian", True, ink_sub), (self.card_key_rect.x + 44, self.card_key_rect.y + 60))

        btn_k_txt = "[SUDAH ADA]" if (has_key or gate_open) else ("[TEMPA KUNCI]" if can_craft_key else "[BAHAN KURANG]")
        draw_panel_9slice(screen, self.btn_key_rect, "Big Wood 2 Btn.png" if can_craft_key else "Big Dark Btn.png", scale=1, kit=kit)
        bk_t = self.font_btn.render(btn_k_txt, True, ink_green if can_craft_key else TEXT_MUTED_DARK)
        screen.blit(bk_t, bk_t.get_rect(center=self.btn_key_rect.center))

        # ======================================================================
        # CARD 3: RACIK HEALTH POTION
        # ======================================================================
        radish_c = inv.get_item_count("radish") if inv else 0
        bottle_c = inv.get_item_count("bottle_empty") if inv else 0
        potion_c = inv.get_item_count("potion_red") if inv else 0
        can_craft_potion = (radish_c >= 1 and bottle_c >= 1)

        draw_panel_9slice(screen, self.card_potion_rect, "Tooltips Panel.png", scale=1, kit=kit)
        pt_icon = get_asset_catalog().get_generated_icon("sandtimer", scale=1)
        draw_slot(screen, pygame.Rect(self.card_potion_rect.x + 10, self.card_potion_rect.y + 14, 28, 28), icon=pt_icon, scale=1, kit=kit)
        screen.blit(self.font_card_title.render("[3] Racik Health Potion", True, ink_dark), (self.card_potion_rect.x + 44, self.card_potion_rect.y + 12))

        p_desc = f"Bahan: 1x Lobak ({radish_c}/1) + 1x Botol Kosong ({bottle_c}/1) | Potion: {potion_c}"
        p_col = ink_green if can_craft_potion else ink_red
        screen.blit(self.font_body.render(p_desc, True, p_col), (self.card_potion_rect.x + 44, self.card_potion_rect.y + 36))
        screen.blit(self.font_xs.render("Memulihkan HP hero saat bertarung melawan musuh atau boss", True, ink_sub), (self.card_potion_rect.x + 44, self.card_potion_rect.y + 60))

        btn_p_txt = "[RACIK POTION]" if can_craft_potion else "[BAHAN KURANG]"
        draw_panel_9slice(screen, self.btn_potion_rect, "Big Wood 2 Btn.png" if can_craft_potion else "Big Dark Btn.png", scale=1, kit=kit)
        bp_t = self.font_btn.render(btn_p_txt, True, ink_green if can_craft_potion else TEXT_MUTED_DARK)
        screen.blit(bp_t, bp_t.get_rect(center=self.btn_potion_rect.center))

        # ======================================================================
        # FOOTER: STATUS PESAN & PETUNJUK (Tooltips Panel cream-white, zero mid-tone)
        # ======================================================================
        footer_rect = pygame.Rect(self.modal_rect.x + 20, self.modal_rect.bottom - 58, self.modal_rect.width - 40, 46)
        draw_panel_9slice(screen, footer_rect, "Tooltips Panel.png", scale=1, kit=kit)
        if self.status_color == config.RED:
            msg_col = ink_red
        elif self.status_color == config.GREEN:
            msg_col = ink_green
        elif self.status_color == config.YELLOW:
            msg_col = ink_warn
        else:
            msg_col = ACCENT_BLUE
        msg_s = self.font_body.render(self.status_msg, True, msg_col)
        screen.blit(msg_s, (footer_rect.x + 12, footer_rect.y + 5))

        hint_s = self.font_xs.render("Gunakan tombol [1..3] atau Klik Mouse · Tekan [E] atau [ESC] untuk Tutup", True, ink_sub)
        screen.blit(hint_s, (footer_rect.x + 12, footer_rect.y + 24))

