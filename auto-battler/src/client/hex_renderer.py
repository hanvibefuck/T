"""
Hex Grid Renderer
=================
Converts hex grid coordinates to pixel positions and renders the board.

Hex geometry (flat-top hexagon):
  width = size * 2
  height = sqrt(3) * size
  
Offset rendering (odd-q):
  pixel_x = col * (3/4 * width)
  pixel_y = row * height + (col % 2) * (height / 2)

Provides:
- Coordinate conversion (hex <-> pixel)
- Grid drawing (tiles, highlights, overlays)
- Mouse picking (pixel -> hex)
- Board regions (player side, bench, etc.)
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Set
import math

from ..core.grid.hex_grid import OffsetCoord, HexGrid, TileType
from .renderer import Renderer, RenderLayer, RenderConfig


@dataclass
class HexRenderConfig:
    """Configuration for hex grid rendering."""
    hex_size: float = 48.0        # Radius of hexagon (center to vertex)
    board_offset_x: float = 200.0  # Board position on screen
    board_offset_y: float = 150.0
    
    # Colors
    tile_color_empty: Tuple = (40, 45, 60, 200)
    tile_color_player: Tuple = (30, 60, 40, 200)
    tile_color_enemy: Tuple = (60, 30, 30, 200)
    tile_color_blocked: Tuple = (20, 20, 20, 150)
    tile_color_highlight: Tuple = (80, 200, 80, 150)
    tile_color_selected: Tuple = (200, 200, 80, 200)
    tile_color_attack_range: Tuple = (200, 80, 80, 100)
    tile_border_color: Tuple = (80, 85, 100, 255)
    
    # Board layout
    player_rows: Tuple[int, ...] = (4, 5, 6, 7)  # Rows for player's units
    enemy_rows: Tuple[int, ...] = (0, 1, 2, 3)   # Rows for enemy units
    
    # Visual
    tile_gap: float = 2.0  # Gap between tiles
    show_coordinates: bool = False
    hex_orientation: str = "flat"  # "flat" or "pointy"


class HexRenderer:
    """
    Renders the hex grid board.
    
    Handles:
    - Drawing all hex tiles with appropriate colors
    - Highlighting valid placement positions
    - Showing attack ranges
    - Mouse-to-hex coordinate picking
    - Drawing bench slots
    """

    def __init__(self, config: Optional[HexRenderConfig] = None):
        self.config = config or HexRenderConfig()
        
        # Pre-calculated hex geometry
        self._hex_width = self.config.hex_size * 2
        self._hex_height = math.sqrt(3) * self.config.hex_size
        
        # State
        self._highlighted_tiles: Set[OffsetCoord] = set()
        self._selected_tile: Optional[OffsetCoord] = None
        self._attack_range_tiles: Set[OffsetCoord] = set()
        self._valid_placement_tiles: Set[OffsetCoord] = set()

    # ============================================================
    # COORDINATE CONVERSION
    # ============================================================

    def hex_to_pixel(self, coord: OffsetCoord) -> Tuple[float, float]:
        """
        Convert hex offset coordinate to pixel position (center of hex).
        Uses odd-q offset with flat-top hexagons.
        """
        size = self.config.hex_size
        
        # Flat-top hex positioning (odd-q)
        x = size * (3.0 / 2.0) * coord.col
        y = size * math.sqrt(3) * (coord.row + 0.5 * (coord.col & 1))
        
        # Apply board offset
        x += self.config.board_offset_x
        y += self.config.board_offset_y
        
        return x, y

    def pixel_to_hex(self, pixel_x: float, pixel_y: float) -> OffsetCoord:
        """
        Convert pixel position to hex offset coordinate.
        Uses cube coordinate rounding for accuracy.
        """
        size = self.config.hex_size
        
        # Remove board offset
        px = pixel_x - self.config.board_offset_x
        py = pixel_y - self.config.board_offset_y
        
        # Flat-top: pixel to fractional axial
        q = (2.0 / 3.0 * px) / size
        r = (-1.0 / 3.0 * px + math.sqrt(3) / 3.0 * py) / size
        
        # Round to nearest hex (cube rounding)
        s = -q - r
        rq = round(q)
        rr = round(r)
        rs = round(s)
        
        q_diff = abs(rq - q)
        r_diff = abs(rr - r)
        s_diff = abs(rs - s)
        
        if q_diff > r_diff and q_diff > s_diff:
            rq = -rr - rs
        elif r_diff > s_diff:
            rr = -rq - rs
        
        # Convert axial to offset (odd-q)
        col = int(rq)
        row = int(rr + (rq - (int(rq) & 1)) // 2)
        
        return OffsetCoord(col, row)

    def get_hex_corners(self, center_x: float, center_y: float) -> List[Tuple[float, float]]:
        """Get the 6 corner points of a hexagon at center position."""
        corners = []
        for i in range(6):
            angle_deg = 60 * i  # Flat-top starts at 0 degrees
            angle_rad = math.radians(angle_deg)
            cx = center_x + self.config.hex_size * math.cos(angle_rad)
            cy = center_y + self.config.hex_size * math.sin(angle_rad)
            corners.append((cx, cy))
        return corners

    # ============================================================
    # RENDERING
    # ============================================================

    def render_grid(self, renderer: Renderer, grid: HexGrid, 
                    unit_positions: Dict[str, OffsetCoord] = None):
        """
        Render the entire hex grid.
        
        Args:
            renderer: The rendering backend
            grid: Game hex grid
            unit_positions: Dict of unit_id -> position (for coloring)
        """
        for col in range(grid.width):
            for row in range(grid.height):
                coord = OffsetCoord(col, row)
                tile = grid.get_tile(coord)
                if not tile:
                    continue
                
                px, py = self.hex_to_pixel(coord)
                color = self._get_tile_color(coord, tile)
                
                # Draw hex tile
                renderer.draw_sprite(
                    "hex_tile", px, py,
                    layer=RenderLayer.GRID,
                    color=color,
                    scale=self.config.hex_size / 48.0,
                    z_order=row,
                )
                
                # Draw border
                renderer.draw_sprite(
                    "hex_border", px, py,
                    layer=RenderLayer.GRID,
                    color=self.config.tile_border_color,
                    scale=self.config.hex_size / 48.0,
                    z_order=row + 1,
                )
                
                # Draw coordinate text (debug)
                if self.config.show_coordinates:
                    renderer.draw_text(
                        f"{col},{row}", px - 10, py - 5,
                        layer=RenderLayer.DEBUG,
                        color=(150, 150, 150, 200),
                        font_size=10,
                    )

    def render_highlights(self, renderer: Renderer):
        """Render highlighted tiles (valid moves, attack range, etc.)."""
        # Valid placement highlights
        for coord in self._valid_placement_tiles:
            px, py = self.hex_to_pixel(coord)
            renderer.draw_sprite(
                "hex_highlight", px, py,
                layer=RenderLayer.GRID_HIGHLIGHTS,
                color=self.config.tile_color_highlight,
                scale=self.config.hex_size / 48.0,
            )
        
        # Attack range
        for coord in self._attack_range_tiles:
            px, py = self.hex_to_pixel(coord)
            renderer.draw_sprite(
                "hex_highlight", px, py,
                layer=RenderLayer.GRID_HIGHLIGHTS,
                color=self.config.tile_color_attack_range,
                scale=self.config.hex_size / 48.0,
            )
        
        # Selected tile
        if self._selected_tile:
            px, py = self.hex_to_pixel(self._selected_tile)
            renderer.draw_sprite(
                "hex_highlight", px, py,
                layer=RenderLayer.GRID_HIGHLIGHTS,
                color=self.config.tile_color_selected,
                scale=self.config.hex_size / 48.0,
            )

    def render_units(self, renderer: Renderer, units: List[Dict]):
        """
        Render all units on the board.
        
        Args:
            units: List of unit render data dicts with keys:
                   position, sprite_id, hp, max_hp, mana, max_mana, 
                   star_level, is_alive, status_effects
        """
        for unit_data in units:
            pos = unit_data.get("position")
            if not pos:
                continue
            
            coord = OffsetCoord(pos["col"], pos["row"])
            px, py = self.hex_to_pixel(coord)
            
            # Unit sprite
            sprite_id = unit_data.get("sprite_id", "unit_default")
            star_level = unit_data.get("star_level", 1)
            
            # Star color tint
            star_colors = {
                1: (255, 255, 255, 255),
                2: (100, 200, 255, 255),
                3: (255, 215, 0, 255),
            }
            color = star_colors.get(star_level, (255, 255, 255, 255))
            
            renderer.draw_sprite(
                sprite_id, px, py,
                layer=RenderLayer.UNITS,
                color=color,
                scale=1.0 + (star_level - 1) * 0.1,
                z_order=pos["row"],
            )
            
            # Health bar
            hp = unit_data.get("hp", 0)
            max_hp = unit_data.get("max_hp", 1)
            hp_pct = hp / max(1, max_hp)
            
            bar_y = py - self.config.hex_size * 0.8
            bar_width = self.config.hex_size * 1.2
            bar_height = 5.0
            
            # Background
            renderer.draw_rect(
                px - bar_width / 2, bar_y,
                bar_width, bar_height,
                color=(40, 40, 40, 200),
                layer=RenderLayer.UI_WORLD,
            )
            # HP fill
            hp_color = (50, 200, 50, 255) if hp_pct > 0.5 else (200, 200, 50, 255) if hp_pct > 0.25 else (200, 50, 50, 255)
            renderer.draw_rect(
                px - bar_width / 2, bar_y,
                bar_width * hp_pct, bar_height,
                color=hp_color,
                layer=RenderLayer.UI_WORLD,
                z_order=1,
            )
            
            # Mana bar
            mana = unit_data.get("mana", 0)
            max_mana = unit_data.get("max_mana", 1)
            mana_pct = mana / max(1, max_mana)
            
            mana_y = bar_y + bar_height + 1
            renderer.draw_rect(
                px - bar_width / 2, mana_y,
                bar_width, 3.0,
                color=(20, 20, 40, 200),
                layer=RenderLayer.UI_WORLD,
            )
            renderer.draw_rect(
                px - bar_width / 2, mana_y,
                bar_width * mana_pct, 3.0,
                color=(80, 120, 255, 255),
                layer=RenderLayer.UI_WORLD,
                z_order=1,
            )
            
            # Star indicators
            star_y = py + self.config.hex_size * 0.7
            for i in range(star_level):
                star_x = px + (i - (star_level - 1) / 2) * 10
                renderer.draw_sprite(
                    "star", star_x, star_y,
                    layer=RenderLayer.UI_WORLD,
                    color=(255, 215, 0, 255),
                    scale=0.3,
                )

    # ============================================================
    # INTERACTION
    # ============================================================

    def set_highlighted(self, tiles: Set[OffsetCoord]):
        """Set tiles to highlight (valid placements, etc.)."""
        self._highlighted_tiles = tiles

    def set_valid_placements(self, tiles: Set[OffsetCoord]):
        """Set valid placement tiles (shown during drag)."""
        self._valid_placement_tiles = tiles

    def set_attack_range(self, tiles: Set[OffsetCoord]):
        """Show attack range for selected unit."""
        self._attack_range_tiles = tiles

    def set_selected(self, coord: Optional[OffsetCoord]):
        """Set the currently selected tile."""
        self._selected_tile = coord

    def clear_highlights(self):
        """Clear all highlights."""
        self._highlighted_tiles.clear()
        self._valid_placement_tiles.clear()
        self._attack_range_tiles.clear()
        self._selected_tile = None

    # ============================================================
    # BENCH RENDERING
    # ============================================================

    def render_bench(self, renderer: Renderer, bench_units: List[Dict],
                     bench_x: float = 200.0, bench_y: float = 900.0,
                     slot_spacing: float = 70.0):
        """
        Render the bench (unit storage below the board).
        
        Args:
            bench_units: List of unit data on bench (up to 9 slots)
        """
        max_slots = 9
        
        for i in range(max_slots):
            slot_x = bench_x + i * slot_spacing
            
            # Draw slot background
            renderer.draw_rect(
                slot_x - 28, bench_y - 28,
                56, 56,
                color=(50, 50, 60, 180),
                layer=RenderLayer.UI_OVERLAY,
            )
            
            # Draw unit if present
            if i < len(bench_units) and bench_units[i]:
                unit = bench_units[i]
                sprite_id = unit.get("sprite_id", "unit_default")
                renderer.draw_sprite(
                    sprite_id, slot_x, bench_y,
                    layer=RenderLayer.UI_OVERLAY,
                    scale=0.8,
                    z_order=1,
                )

    # ============================================================
    # UTILITY
    # ============================================================

    def _get_tile_color(self, coord: OffsetCoord, tile) -> Tuple:
        """Get tile color based on state."""
        if tile.tile_type == TileType.BLOCKED:
            return self.config.tile_color_blocked
        
        if coord in self._highlighted_tiles:
            return self.config.tile_color_highlight
        
        if coord.row in self.config.player_rows:
            return self.config.tile_color_player
        elif coord.row in self.config.enemy_rows:
            return self.config.tile_color_enemy
        
        return self.config.tile_color_empty

    def get_board_bounds(self, grid: HexGrid) -> Tuple[float, float, float, float]:
        """Get pixel bounds of the entire board (min_x, min_y, max_x, max_y)."""
        min_x = float('inf')
        min_y = float('inf')
        max_x = float('-inf')
        max_y = float('-inf')
        
        for col in range(grid.width):
            for row in range(grid.height):
                px, py = self.hex_to_pixel(OffsetCoord(col, row))
                min_x = min(min_x, px - self.config.hex_size)
                min_y = min(min_y, py - self.config.hex_size)
                max_x = max(max_x, px + self.config.hex_size)
                max_y = max(max_y, py + self.config.hex_size)
        
        return min_x, min_y, max_x, max_y
