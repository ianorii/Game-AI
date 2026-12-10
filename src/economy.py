"""
economy.py - Sistem Ekonomi, Koin, dan Toko Desa Sunnyside (Fase 1A)

Fitur:
  1. Dompet Koin (Coin Wallet): Koin awal hero dikonfigurasi (default 50 koin).
  2. Toko Desa: Bangunan toko desa dengan barang beli & jual.
     - Jual: Hasil panen (radish, wheat), egg, milk, fish, wood, rock.
     - Beli: Benih (seeds_radish, seeds_wheat), botol kosong (bottle_empty),
             senjata/zirah/jimat (domain CSP: Kapak Berat, Belati Cepat, Tongkat Api, Kulit, Besi, Jimat).
  3. UI Toko [E]: Antarmuka jual-beli interaktif dengan tab BELI & JUAL.
  4. Serialisasi: to_dict() dan from_dict() untuk save/load state.
"""

from typing import Dict, List, Optional, Tuple, Any
import pygame

import config
from asset_catalog import get_asset_catalog
from inventory import Inventory, ITEM_DEFINITIONS


DEFAULT_SHOP_CATALOG: Dict[str, Dict[str, Any]] = {
    # Barang yang Dijual Toko ke Hero (Hero Membeli)
    "seeds_radish": {"price": 5, "stock": 20, "name": "Benih Lobak", "type": "seed"},
    "seeds_wheat": {"price": 4, "stock": 20, "name": "Benih Gandum", "type": "seed"},
    "bottle_empty": {"price": 8, "stock": 15, "name": "Botol Kosong", "type": "material"},

    # Peralatan Tempur CSP Loadout
    "Kapak Berat": {"price": 35, "stock": 1, "name": "Kapak Berat (+6 DMG)", "type": "weapon"},
    "Belati Cepat": {"price": 25, "stock": 1, "name": "Belati Cepat (+3 DMG)", "type": "weapon"},
    "Tongkat Api": {"price": 40, "stock": 1, "name": "Tongkat Api (+4 DMG)", "type": "weapon"},
    "Kulit": {"price": 20, "stock": 1, "name": "Zirah Kulit (+15 HP)", "type": "armor"},
    "Besi": {"price": 45, "stock": 1, "name": "Zirah Besi (+30 HP)", "type": "armor"},
    "Jimat Vitalitas": {"price": 30, "stock": 1, "name": "Jimat Vitalitas (+25 HP)", "type": "charm"},
    "Jimat Ketahanan": {"price": 30, "stock": 1, "name": "Jimat Ketahanan (Defend)", "type": "charm"},
    "Jimat Keberuntungan": {"price": 35, "stock": 1, "name": "Jimat Keberuntungan", "type": "charm"},
    "Jimat Kritikal": {"price": 35, "stock": 1, "name": "Jimat Kritikal (+4 DMG)", "type": "charm"},
    "Jimat Penawar": {"price": 25, "stock": 1, "name": "Jimat Penawar (+10 Heal)", "type": "charm"},
    "Potion Ekstra": {"price": 22, "stock": 1, "name": "Potion Ekstra (+2 Pcs)", "type": "consumable"},
    "Perisai Kertas": {"price": 18, "stock": 1, "name": "Perisai Kertas (Awal DEF)", "type": "consumable"},
    "Bom Asap": {"price": 24, "stock": 1, "name": "Bom Asap (-15 HP Boss)", "type": "consumable"},
}

DEFAULT_SELL_PRICES: Dict[str, int] = {
    "radish": 10,
    "wheat": 8,
    "egg": 6,
    "milk": 12,
    "fish": 15,
    "rare_fish": 60,
    "wood": 5,
    "rock": 5,
    "potion_red": 18,
}


class Shop:
    """Logika perdagangan toko desa dengan manajemen stok, koin, dan pengali harga dinamis."""

    def __init__(self, stock: Optional[Dict[str, int]] = None):
        self.catalog = dict(DEFAULT_SHOP_CATALOG)
        self.sell_prices = dict(DEFAULT_SELL_PRICES)
        self.price_mods: Dict[str, float] = {}
        self.stock: Dict[str, int] = {}
        for item_id, info in self.catalog.items():
            init_stk = stock.get(item_id, info["stock"]) if stock else info["stock"]
            self.stock[item_id] = init_stk

    def set_price_modifier(self, item_id: str, multiplier: float) -> float:
        """Mengatur pengali harga beli item (di-clamp aman 0.8x s.d. 1.2x)."""
        clamped = max(0.8, min(1.2, float(multiplier)))
        self.price_mods[item_id] = clamped
        return clamped

    def reset_price_mods(self):
        """Mengembalikan seluruh harga beli toko ke harga dasar."""
        self.price_mods.clear()

    def get_buy_price(self, item_id: str) -> int:
        if item_id not in self.catalog:
            return 999
        base = self.catalog[item_id].get("price", 999)
        if base <= 0:
            return 0
        mult = max(0.8, min(1.2, self.price_mods.get(item_id, 1.0)))
        return max(1, int(round(base * mult)))

    def get_sell_price(self, item_id: str) -> int:
        return self.sell_prices.get(item_id, 0)

    def can_buy(self, item_id: str, count: int, coins: int, inventory: Inventory) -> Tuple[bool, str]:
        if item_id not in self.stock:
            return False, "Barang tidak tersedia di toko!"
        if self.stock[item_id] < count:
            return False, "Stok toko habis!"
        cost = self.get_buy_price(item_id) * count
        if coins < cost:
            return False, f"Koin tidak cukup! Butuh {cost} koin (punya {coins})."
        if inventory.is_full() and not inventory.has_item(item_id):
            return False, "Inventori tas hero sudah penuh!"
        return True, "Dapat dibeli."

    def buy_item(self, item_id: str, count: int, coins: int, inventory: Inventory) -> Tuple[bool, int, str]:
        """
        Membeli item dari toko.
        Mengembalikan (sukses, koin_sisa, pesan).
        """
        ok, reason = self.can_buy(item_id, count, coins, inventory)
        if not ok:
            return False, coins, reason

        cost = self.get_buy_price(item_id) * count
        leftover = inventory.add_item(item_id, count)
        if leftover > 0:
            # Revert partial add
            inventory.remove_item(item_id, count - leftover)
            return False, coins, "Gagal memasukkan semua item ke inventori!"

        self.stock[item_id] -= count
        new_coins = coins - cost
        item_name = ITEM_DEFINITIONS.get(item_id, {}).get("name", item_id)
        return True, new_coins, f"Berhasil membeli {count}x {item_name} seharga {cost} koin!"

    def can_sell(self, item_id: str, count: int, inventory: Inventory) -> Tuple[bool, str]:
        if item_id not in self.sell_prices:
            return False, "Toko tidak menerima barang ini!"
        if not inventory.has_item(item_id, count):
            return False, "Jumlah barang di tas tidak mencukupi!"
        return True, "Dapat dijual."

    def sell_item(self, item_id: str, count: int, coins: int, inventory: Inventory) -> Tuple[bool, int, str]:
        """
        Menjual item ke toko.
        Mengembalikan (sukses, koin_baru, pesan).
        """
        ok, reason = self.can_sell(item_id, count, inventory)
        if not ok:
            return False, coins, reason

        revenue = self.get_sell_price(item_id) * count
        if not inventory.remove_item(item_id, count):
            return False, coins, "Gagal mengeluarkan item dari tas!"

        new_coins = coins + revenue
        item_name = ITEM_DEFINITIONS.get(item_id, {}).get("name", item_id)
        return True, new_coins, f"Berhasil menjual {count}x {item_name} seharga {revenue} koin!"

    def to_dict(self) -> Dict[str, Any]:
        return {"stock": dict(self.stock), "price_mods": dict(self.price_mods)}

    def from_dict(self, data: Dict[str, Any]):
        self.stock = dict(data.get("stock", {}))
        self.price_mods = {
            k: max(0.8, min(1.2, float(v)))
            for k, v in data.get("price_mods", {}).items()
        }


def _wrap_text(font: pygame.font.Font, text: str, max_width: int) -> List[str]:
    """Membagi teks ke beberapa baris rapi sesuai lebar piksel maksimal tanpa pemotongan canggung."""
    words = text.split()
    lines = []
    curr: List[str] = []
    for w in words:
        test = " ".join(curr + [w])
        if font.size(test)[0] <= max_width:
            curr.append(w)
        else:
            if curr:
                lines.append(" ".join(curr))
            curr = [w]
    if curr:
        lines.append(" ".join(curr))
    return lines


class ShopUI:
    """Modal UI interaktif Toko Desa dengan Tab Beli dan Jual."""

    def __init__(self):
        self.is_open = False
        self.active_tab = "BUY"  # "BUY" atau "SELL"
        self.selected_item: Optional[str] = None
        self.hover_idx: Optional[int] = None
        self.status_msg = "Selamat datang di Toko Desa Sunnyside!"
        self.status_color = config.WHITE

        from ui.theme import get_theme_fonts

        fonts = get_theme_fonts()
        self.font_title = fonts["panel_title"]
        self.font_tab = fonts["card_title"]
        self.font_body = fonts["body"]
        self.font_xs = fonts["label"]
        self.font_btn = fonts["label_bold"]

        self.modal_rect = pygame.Rect((1024 - 560) // 2, (768 - 440) // 2, 560, 440)
        self.tab_buy_rect = pygame.Rect(self.modal_rect.x + 24, self.modal_rect.y + 54, 120, 32)
        self.tab_sell_rect = pygame.Rect(self.modal_rect.x + 150, self.modal_rect.y + 54, 120, 32)
        self.action_btn_rect = pygame.Rect(self.modal_rect.right - 170, self.modal_rect.bottom - 50, 146, 36)

        # Pagination & Scrolling
        self.page: int = 0
        self.items_per_page: int = 6
        self.prev_btn_rect = pygame.Rect(self.modal_rect.x + 24, self.modal_rect.y + 348, 36, 26)
        self.next_btn_rect = pygame.Rect(self.modal_rect.x + 318, self.modal_rect.y + 348, 36, 26)

    @property
    def visible(self) -> bool:
        """Alias untuk is_open demi konsistensi dengan UI modal lainnya."""
        return self.is_open

    def open(self):
        self.is_open = True
        self.selected_item = None
        self.page = 0
        self.status_msg = "Pilih barang yang ingin ditransaksikan."
        self.status_color = config.WHITE

    def close(self):
        self.is_open = False
        self.selected_item = None

    def toggle(self):
        """Buka atau tutup modal toko secara bergantian."""
        if self.is_open:
            self.close()
        else:
            self.open()

    def handle_event(self, event: pygame.event.Event, shop: Shop, inventory: Inventory, coins: int) -> Tuple[bool, int]:
        """
        Menangani interaksi mouse dan keyboard di antarmuka toko.
        Mengembalikan (event_handled, new_coins).
        """
        if not self.is_open:
            return False, coins

        items = list(shop.catalog.keys()) if self.active_tab == "BUY" else [it for it in shop.sell_prices.keys() if inventory.has_item(it)]
        total_pages = max(1, (len(items) + self.items_per_page - 1) // self.items_per_page)

        if event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_ESCAPE, pygame.K_e):
                self.close()
                return True, coins
            elif event.key in (pygame.K_PAGEUP, pygame.K_LEFT):
                if self.page > 0:
                    self.page -= 1
                return True, coins
            elif event.key in (pygame.K_PAGEDOWN, pygame.K_RIGHT):
                if self.page < total_pages - 1:
                    self.page += 1
                return True, coins
            elif event.key == pygame.K_UP:
                start_idx = self.page * self.items_per_page
                page_items = items[start_idx : start_idx + self.items_per_page]
                if self.selected_item in page_items:
                    curr_i = page_items.index(self.selected_item)
                    if curr_i > 0:
                        self.selected_item = page_items[curr_i - 1]
                    elif self.page > 0:
                        self.page -= 1
                        prev_page_items = items[(self.page) * self.items_per_page : (self.page + 1) * self.items_per_page]
                        if prev_page_items:
                            self.selected_item = prev_page_items[-1]
                elif page_items:
                    self.selected_item = page_items[0]
                return True, coins
            elif event.key == pygame.K_DOWN:
                start_idx = self.page * self.items_per_page
                page_items = items[start_idx : start_idx + self.items_per_page]
                if self.selected_item in page_items:
                    curr_i = page_items.index(self.selected_item)
                    if curr_i < len(page_items) - 1:
                        self.selected_item = page_items[curr_i + 1]
                    elif self.page < total_pages - 1:
                        self.page += 1
                        next_page_items = items[(self.page) * self.items_per_page : (self.page + 1) * self.items_per_page]
                        if next_page_items:
                            self.selected_item = next_page_items[0]
                elif page_items:
                    self.selected_item = page_items[0]
                return True, coins

        elif event.type == pygame.MOUSEWHEEL:
            if event.y > 0 and self.page > 0:
                self.page -= 1
            elif event.y < 0 and self.page < total_pages - 1:
                self.page += 1
            return True, coins

        elif event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 4 and self.page > 0:
                self.page -= 1
                return True, coins
            elif event.button == 5 and self.page < total_pages - 1:
                self.page += 1
                return True, coins
            elif event.button == 1:
                mx, my = event.pos
                if self.tab_buy_rect.collidepoint(mx, my):
                    self.active_tab = "BUY"
                    self.selected_item = None
                    self.page = 0
                    return True, coins
                elif self.tab_sell_rect.collidepoint(mx, my):
                    self.active_tab = "SELL"
                    self.selected_item = None
                    self.page = 0
                    return True, coins

                # Pagination buttons
                if self.prev_btn_rect.collidepoint(mx, my) and self.page > 0:
                    self.page -= 1
                    return True, coins
                if self.next_btn_rect.collidepoint(mx, my) and self.page < total_pages - 1:
                    self.page += 1
                    return True, coins

                # Cek klik pada item list halaman aktif
                start_idx = self.page * self.items_per_page
                page_items = items[start_idx : start_idx + self.items_per_page]
                list_y = self.modal_rect.y + 98
                for i, it in enumerate(page_items):
                    r = pygame.Rect(self.modal_rect.x + 24, list_y + i * 40, 330, 34)
                    if r.collidepoint(mx, my):
                        self.selected_item = it
                        return True, coins

                # Tombol aksi Beli/Jual
                if self.action_btn_rect.collidepoint(mx, my) and self.selected_item:
                    if self.active_tab == "BUY":
                        ok, new_c, msg = shop.buy_item(self.selected_item, 1, coins, inventory)
                        self.status_msg = msg
                        self.status_color = config.GREEN if ok else config.RED
                        return True, new_c
                    else:
                        ok, new_c, msg = shop.sell_item(self.selected_item, 1, coins, inventory)
                        self.status_msg = msg
                        self.status_color = config.GOLD if ok else config.RED
                        return True, new_c

        return True, coins

    def draw(self, screen: pygame.Surface, shop: Shop, inventory: Inventory, coins: int):
        if not self.is_open:
            return
        from ui.kit import draw_panel_9slice, get_ui_kit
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
        ink_gold = (146, 64, 14)

        dimmer = pygame.Surface((1024, 768), pygame.SRCALPHA)
        dimmer.fill((0, 0, 0, 160))
        screen.blit(dimmer, (0, 0))

        # Panel Utama (LiteUI Panel.png + Title Panel 2.png)
        draw_panel_9slice(screen, self.modal_rect, "Panel.png", scale=2, kit=kit)
        hdr_r = pygame.Rect(self.modal_rect.x + 16, self.modal_rect.y + 12, self.modal_rect.w - 32, 36)
        draw_panel_9slice(screen, hdr_r, "Title Panel 2.png", scale=1, kit=kit)

        # Header Title
        title_txt = self.font_title.render("TOKO DESA SUNNYSIDE", True, TEXT_GOLD_ON_DARK)
        screen.blit(title_txt, (hdr_r.x + 12, hdr_r.y + 7))

        # Koin Hero
        coin_icon = get_asset_catalog().get_generated_icon("coin", scale=1)
        cx = hdr_r.right - 145
        cy = hdr_r.y + 9
        screen.blit(coin_icon, (cx, cy))
        screen.blit(self.font_body.render(f"{coins} Koin", True, TEXT_GOLD_ON_DARK), (cx + 20, hdr_r.y + 8))

        # Tabs: BELI vs JUAL (Big Wood 2 Btn vs Big Dark Btn)
        draw_panel_9slice(screen, self.tab_buy_rect, "Big Wood 2 Btn.png" if self.active_tab == "BUY" else "Big Dark Btn.png", scale=1, kit=kit)
        draw_panel_9slice(screen, self.tab_sell_rect, "Big Wood 2 Btn.png" if self.active_tab == "SELL" else "Big Dark Btn.png", scale=1, kit=kit)

        b_lbl = self.font_tab.render("BELI BARANG", True, ink_dark if self.active_tab == "BUY" else TEXT_LIGHT)
        s_lbl = self.font_tab.render("JUAL HASIL", True, ink_dark if self.active_tab == "SELL" else TEXT_LIGHT)
        screen.blit(b_lbl, b_lbl.get_rect(center=self.tab_buy_rect.center))
        screen.blit(s_lbl, s_lbl.get_rect(center=self.tab_sell_rect.center))
        act_tab_rect = self.tab_buy_rect if self.active_tab == "BUY" else self.tab_sell_rect
        pygame.draw.line(screen, (232, 184, 74), (act_tab_rect.x + 10, act_tab_rect.bottom - 3), (act_tab_rect.right - 10, act_tab_rect.bottom - 3), 2)

        # Item List dengan Pagination
        list_y = self.modal_rect.y + 98
        items = list(shop.catalog.keys()) if self.active_tab == "BUY" else [it for it in shop.sell_prices.keys() if inventory.has_item(it)]
        total_pages = max(1, (len(items) + self.items_per_page - 1) // self.items_per_page)
        self.page = max(0, min(self.page, total_pages - 1))

        if not items and self.active_tab == "SELL":
            empty_card = pygame.Rect(self.modal_rect.x + 24, list_y, 330, 56)
            draw_panel_9slice(screen, empty_card, "Tooltips Panel.png", scale=1, kit=kit)
            screen.blit(self.font_body.render("Tidak ada barang di tas yang dapat dijual.", True, ink_sub), (empty_card.x + 12, empty_card.y + 18))

        start_idx = self.page * self.items_per_page
        page_items = items[start_idx : start_idx + self.items_per_page]

        for i, it in enumerate(page_items):
            row_rect = pygame.Rect(self.modal_rect.x + 24, list_y + i * 40, 330, 34)
            is_sel = (it == self.selected_item)
            draw_panel_9slice(screen, row_rect, "Gold Desc Frame.png" if is_sel else "Tooltips Panel.png", scale=1, kit=kit)

            name = ITEM_DEFINITIONS.get(it, {}).get("name", it)
            if self.active_tab == "BUY":
                price = shop.get_buy_price(it)
                stk = shop.stock.get(it, 0)
                txt = self.font_body.render(f"{name}", True, ink_dark)
                info = self.font_xs.render(f"{price} Koin (Stok: {stk})", True, ink_gold)
            else:
                price = shop.get_sell_price(it)
                owned = inventory.get_item_count(it)
                txt = self.font_body.render(f"{name}", True, ink_dark)
                info = self.font_xs.render(f"{price} Koin (Punya: {owned})", True, ink_gold)

            screen.blit(txt, (row_rect.x + 10, row_rect.y + 8))
            screen.blit(info, (row_rect.right - info.get_width() - 10, row_rect.y + 8))

        # Kontrol Halaman (Pagination Bar) — teks halaman bersih tanpa bingkai input
        if total_pages > 1:
            draw_panel_9slice(screen, self.prev_btn_rect, "Big Wood 2 Btn.png" if self.page > 0 else "Big Dark Btn.png", scale=1, kit=kit)
            p_txt = self.font_body.render("<", True, ink_dark if self.page > 0 else TEXT_MUTED_DARK)
            screen.blit(p_txt, p_txt.get_rect(center=self.prev_btn_rect.center))

            page_card = pygame.Rect(
                self.prev_btn_rect.right + 4,
                self.prev_btn_rect.y,
                self.next_btn_rect.x - self.prev_btn_rect.right - 8,
                self.prev_btn_rect.h,
            )
            page_txt = self.font_xs.render(f"Hal {self.page + 1} / {total_pages}  ·  Scroll / Panah", True, TEXT_LIGHT)
            screen.blit(page_txt, page_txt.get_rect(center=page_card.center))

            draw_panel_9slice(screen, self.next_btn_rect, "Big Wood 2 Btn.png" if self.page < total_pages - 1 else "Big Dark Btn.png", scale=1, kit=kit)
            n_txt = self.font_body.render(">", True, ink_dark if self.page < total_pages - 1 else TEXT_MUTED_DARK)
            screen.blit(n_txt, n_txt.get_rect(center=self.next_btn_rect.center))

        # Detail Panel Kanan (Tooltips Panel.png)
        det_rect = pygame.Rect(self.modal_rect.x + 368, list_y, 168, 224)
        draw_panel_9slice(screen, det_rect, "Tooltips Panel.png", scale=1, kit=kit)

        if self.selected_item:
            defn = ITEM_DEFINITIONS.get(self.selected_item, {})
            screen.blit(self.font_tab.render(defn.get("name", self.selected_item), True, ACCENT_BLUE), (det_rect.x + 10, det_rect.y + 10))
            screen.blit(self.font_xs.render(f"Kategori: {defn.get('category','').upper()}", True, ink_sub), (det_rect.x + 10, det_rect.y + 32))
            desc_text = defn.get("desc", "")
            wrapped = _wrap_text(self.font_xs, desc_text, det_rect.width - 20)
            for li, line in enumerate(wrapped[:5]):
                screen.blit(self.font_xs.render(line, True, ink_dark), (det_rect.x + 10, det_rect.y + 54 + li * 17))

            price = shop.get_buy_price(self.selected_item) if self.active_tab == "BUY" else shop.get_sell_price(self.selected_item)
            screen.blit(self.font_tab.render(f"Nilai: {price} Koin", True, ink_gold), (det_rect.x + 10, det_rect.y + 150))
        else:
            screen.blit(self.font_xs.render("Pilih item untuk", True, ink_sub), (det_rect.x + 14, det_rect.y + 80))
            screen.blit(self.font_xs.render("melihat detailnya.", True, ink_sub), (det_rect.x + 14, det_rect.y + 100))

        # Tombol Aksi 3 keadaan: aktif (mampu/bisa), nonaktif alasan (koin/stok), atau belum memilih
        can_act = False
        btn_label = "BELI (1x)" if self.active_tab == "BUY" else "JUAL (1x)"
        if self.selected_item:
            if self.active_tab == "BUY":
                sel_price = shop.get_buy_price(self.selected_item)
                sel_stk = shop.stock.get(self.selected_item, 0)
                if sel_stk <= 0:
                    btn_label = "Stok Habis"
                elif coins < sel_price:
                    btn_label = "Koin Kurang"
                else:
                    can_act = True
            else:
                can_act = inventory.has_item(self.selected_item)
        else:
            btn_label = "Pilih Item"
        draw_panel_9slice(screen, self.action_btn_rect, "Big Wood 2 Btn.png" if can_act else "Big Dark Btn.png", scale=1, kit=kit)
        lbl_col = ACCENT_GREEN if can_act else (ACCENT_RED if (self.selected_item and not can_act) else (156, 163, 175))
        lbl = self.font_btn.render(btn_label, True, lbl_col)
        screen.blit(lbl, lbl.get_rect(center=self.action_btn_rect.center))

        # Status Bar Bawah dalam Tooltips Panel cream-white (tanpa teks di Panel.png mid-tone)
        status_card = pygame.Rect(
            self.modal_rect.x + 24,
            self.modal_rect.bottom - 50,
            self.action_btn_rect.x - self.modal_rect.x - 32,
            36,
        )
        draw_panel_9slice(screen, status_card, "Tooltips Panel.png", scale=1, kit=kit)
        if self.status_color == config.RED:
            msg_col = ACCENT_RED
        elif self.status_color == config.GREEN:
            msg_col = ACCENT_GREEN
        elif self.status_color == config.GOLD:
            msg_col = ink_gold
        else:
            msg_col = ink_dark
        msg_text = self.status_msg
        max_msg_w = status_card.w - 20
        while self.font_xs.size(msg_text)[0] > max_msg_w and len(msg_text) > 10:
            msg_text = msg_text[:-4] + "..."
        msg_surf = self.font_xs.render(msg_text, True, msg_col)
        screen.blit(msg_surf, (status_card.x + 10, status_card.y + (status_card.h - msg_surf.get_height()) // 2))
