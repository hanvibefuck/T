"""
Client Rendering Module
=======================
Visual representation, animations, UI overlays, and client-side presentation.
Framework-agnostic rendering interface with hex grid display.
"""

from .renderer import Renderer, RenderConfig, Camera, Viewport
from .hex_renderer import HexRenderer, HexRenderConfig
from .animation import AnimationSystem, Animation, AnimationType, Tween, EaseFunction
from .ui import UIManager, UIPanel, UIElement, UIEventType

__all__ = [
    "Renderer", "RenderConfig", "Camera", "Viewport",
    "HexRenderer", "HexRenderConfig",
    "AnimationSystem", "Animation", "AnimationType", "Tween", "EaseFunction",
    "UIManager", "UIPanel", "UIElement", "UIEventType",
]
