"""
Core Renderer
=============
Framework-agnostic rendering system.
Provides abstract interface for rendering the game board, units, UI.

This module defines the rendering pipeline:
1. Update camera/viewport
2. Render board (hex grid)
3. Render units (sprites/models)
4. Render effects (particles, VFX)
5. Render UI overlays

Can be implemented with:
- Pygame / Pyglet (2D)
- Godot / Unity (3D)
- HTML5 Canvas / WebGL
- Terminal (ASCII for debugging)
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Any
from enum import Enum, auto
import math


# ============================================================
# CAMERA & VIEWPORT
# ============================================================

@dataclass
class Viewport:
    """Screen viewport dimensions."""
    width: int = 1920
    height: int = 1080
    scale: float = 1.0
    
    @property
    def center(self) -> Tuple[float, float]:
        return self.width / 2, self.height / 2


@dataclass
class Camera:
    """
    2D Camera for viewing the game board.
    Supports pan, zoom, and smooth transitions.
    """
    x: float = 0.0
    y: float = 0.0
    zoom: float = 1.0
    rotation: float = 0.0  # Degrees
    
    # Smooth movement
    target_x: float = 0.0
    target_y: float = 0.0
    target_zoom: float = 1.0
    lerp_speed: float = 5.0
    
    # Constraints
    min_zoom: float = 0.5
    max_zoom: float = 2.0
    
    # Bounds (world coordinates)
    bounds_min_x: float = -500.0
    bounds_max_x: float = 1500.0
    bounds_min_y: float = -500.0
    bounds_max_y: float = 1500.0

    def update(self, delta_time: float):
        """Smooth camera movement toward target."""
        t = min(1.0, self.lerp_speed * delta_time)
        self.x += (self.target_x - self.x) * t
        self.y += (self.target_y - self.y) * t
        self.zoom += (self.target_zoom - self.zoom) * t

    def set_target(self, x: float, y: float):
        """Set camera target position."""
        self.target_x = max(self.bounds_min_x, min(self.bounds_max_x, x))
        self.target_y = max(self.bounds_min_y, min(self.bounds_max_y, y))

    def set_zoom(self, zoom: float):
        """Set target zoom level."""
        self.target_zoom = max(self.min_zoom, min(self.max_zoom, zoom))

    def snap_to(self, x: float, y: float):
        """Instantly move camera (no lerp)."""
        self.x = self.target_x = x
        self.y = self.target_y = y

    def world_to_screen(self, world_x: float, world_y: float, viewport: Viewport) -> Tuple[float, float]:
        """Convert world coordinates to screen coordinates."""
        sx = (world_x - self.x) * self.zoom + viewport.width / 2
        sy = (world_y - self.y) * self.zoom + viewport.height / 2
        return sx, sy

    def screen_to_world(self, screen_x: float, screen_y: float, viewport: Viewport) -> Tuple[float, float]:
        """Convert screen coordinates to world coordinates."""
        wx = (screen_x - viewport.width / 2) / self.zoom + self.x
        wy = (screen_y - viewport.height / 2) / self.zoom + self.y
        return wx, wy


# ============================================================
# RENDER LAYERS
# ============================================================

class RenderLayer(Enum):
    """Render order layers (lower = rendered first/behind)."""
    BACKGROUND = 0
    GRID = 1
    GRID_HIGHLIGHTS = 2
    SHADOWS = 3
    UNITS = 4
    EFFECTS_BELOW = 5
    PROJECTILES = 6
    EFFECTS_ABOVE = 7
    UI_WORLD = 8      # HP bars, damage numbers
    UI_OVERLAY = 9    # Screen-space UI
    UI_POPUP = 10     # Popups, tooltips
    DEBUG = 99


@dataclass
class RenderCommand:
    """A single render command in the queue."""
    layer: RenderLayer
    command_type: str  # "sprite", "text", "rect", "circle", "line", "hex"
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0
    color: Tuple[int, int, int, int] = (255, 255, 255, 255)  # RGBA
    sprite_id: str = ""
    text: str = ""
    font_size: int = 16
    rotation: float = 0.0
    scale: float = 1.0
    z_order: int = 0  # Within layer
    metadata: Dict = field(default_factory=dict)


# ============================================================
# RENDER CONFIG
# ============================================================

@dataclass
class RenderConfig:
    """Global rendering configuration."""
    viewport: Viewport = field(default_factory=Viewport)
    target_fps: int = 60
    vsync: bool = True
    
    # Colors
    background_color: Tuple[int, int, int] = (20, 20, 30)
    grid_color: Tuple[int, int, int, int] = (60, 60, 80, 200)
    grid_highlight_color: Tuple[int, int, int, int] = (100, 200, 100, 150)
    
    # Unit rendering
    unit_size: float = 48.0  # Pixels
    health_bar_height: float = 6.0
    health_bar_width: float = 44.0
    mana_bar_height: float = 4.0
    
    # Damage numbers
    show_damage_numbers: bool = True
    damage_number_duration: float = 1.5
    
    # Debug
    show_fps: bool = True
    show_grid_coords: bool = False
    show_pathfinding: bool = False


# ============================================================
# RENDERER
# ============================================================

class Renderer:
    """
    Framework-agnostic renderer.
    
    Collects render commands each frame, sorts by layer, and provides
    them for the actual rendering backend to draw.
    
    Usage:
        renderer = Renderer(config)
        
        # Each frame:
        renderer.begin_frame()
        renderer.draw_sprite("unit_warrior", x, y, layer=RenderLayer.UNITS)
        renderer.draw_text("100", x, y, color=RED, layer=RenderLayer.UI_WORLD)
        commands = renderer.end_frame()
        # Pass commands to backend (pygame, canvas, etc.)
    """

    def __init__(self, config: Optional[RenderConfig] = None):
        self.config = config or RenderConfig()
        self.camera = Camera()
        
        # Render queue
        self._commands: List[RenderCommand] = []
        self._frame_count: int = 0
        
        # Performance
        self._last_frame_time: float = 0.0
        self._fps: float = 0.0
        self._frame_times: List[float] = []

    def begin_frame(self):
        """Start a new frame. Clears command queue."""
        self._commands.clear()
        self._frame_count += 1

    def end_frame(self) -> List[RenderCommand]:
        """
        End frame. Returns sorted render commands.
        Sorted by layer, then z_order within layer.
        """
        self._commands.sort(key=lambda c: (c.layer.value, c.z_order))
        return self._commands.copy()

    # --- Drawing Primitives ---

    def draw_sprite(self, sprite_id: str, x: float, y: float,
                    layer: RenderLayer = RenderLayer.UNITS,
                    scale: float = 1.0, rotation: float = 0.0,
                    color: Tuple = (255, 255, 255, 255),
                    z_order: int = 0, **metadata):
        """Draw a sprite at position."""
        self._commands.append(RenderCommand(
            layer=layer,
            command_type="sprite",
            x=x, y=y,
            sprite_id=sprite_id,
            scale=scale,
            rotation=rotation,
            color=color,
            z_order=z_order,
            metadata=metadata,
        ))

    def draw_text(self, text: str, x: float, y: float,
                  layer: RenderLayer = RenderLayer.UI_WORLD,
                  color: Tuple = (255, 255, 255, 255),
                  font_size: int = 16, z_order: int = 0):
        """Draw text at position."""
        self._commands.append(RenderCommand(
            layer=layer,
            command_type="text",
            x=x, y=y,
            text=text,
            color=color,
            font_size=font_size,
            z_order=z_order,
        ))

    def draw_rect(self, x: float, y: float, width: float, height: float,
                  color: Tuple = (255, 255, 255, 255),
                  layer: RenderLayer = RenderLayer.UI_WORLD,
                  filled: bool = True, z_order: int = 0):
        """Draw a rectangle."""
        self._commands.append(RenderCommand(
            layer=layer,
            command_type="rect",
            x=x, y=y,
            width=width, height=height,
            color=color,
            z_order=z_order,
            metadata={"filled": filled},
        ))

    def draw_circle(self, x: float, y: float, radius: float,
                    color: Tuple = (255, 255, 255, 255),
                    layer: RenderLayer = RenderLayer.EFFECTS_ABOVE,
                    z_order: int = 0):
        """Draw a circle."""
        self._commands.append(RenderCommand(
            layer=layer,
            command_type="circle",
            x=x, y=y,
            width=radius,
            color=color,
            z_order=z_order,
        ))

    def draw_line(self, x1: float, y1: float, x2: float, y2: float,
                  color: Tuple = (255, 255, 255, 255),
                  layer: RenderLayer = RenderLayer.DEBUG,
                  width: float = 1.0, z_order: int = 0):
        """Draw a line."""
        self._commands.append(RenderCommand(
            layer=layer,
            command_type="line",
            x=x1, y=y1,
            width=x2, height=y2,  # Reuse width/height for end point
            color=color,
            z_order=z_order,
            metadata={"line_width": width},
        ))

    # --- Utility ---

    def update(self, delta_time: float):
        """Update camera and track FPS."""
        self.camera.update(delta_time)
        
        # FPS tracking
        self._frame_times.append(delta_time)
        if len(self._frame_times) > 60:
            self._frame_times.pop(0)
        if self._frame_times:
            avg_dt = sum(self._frame_times) / len(self._frame_times)
            self._fps = 1.0 / max(0.001, avg_dt)

    @property
    def fps(self) -> float:
        return self._fps

    @property
    def frame_count(self) -> int:
        return self._frame_count
