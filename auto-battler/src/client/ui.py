"""
UI System
=========
Manages all UI panels, elements, and interactions.

Panels:
- Shop panel (bottom)
- Player info (top)
- Unit info (tooltip on hover)
- Phase timer
- Combat results
- Scoreboard
- Settings

UI is data-driven: server sends state, UI reflects it.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Callable, Tuple, Any
from enum import Enum, auto


class UIEventType(Enum):
    """UI interaction events."""
    CLICK = auto()
    HOVER_ENTER = auto()
    HOVER_EXIT = auto()
    DRAG_START = auto()
    DRAG_MOVE = auto()
    DRAG_END = auto()
    KEY_PRESS = auto()
    SCROLL = auto()


@dataclass
class UIEvent:
    """A UI interaction event."""
    event_type: UIEventType
    element_id: str = ""
    x: float = 0.0
    y: float = 0.0
    data: Dict = field(default_factory=dict)


class UIAnchor(Enum):
    """Anchor point for UI positioning."""
    TOP_LEFT = auto()
    TOP_CENTER = auto()
    TOP_RIGHT = auto()
    CENTER_LEFT = auto()
    CENTER = auto()
    CENTER_RIGHT = auto()
    BOTTOM_LEFT = auto()
    BOTTOM_CENTER = auto()
    BOTTOM_RIGHT = auto()


@dataclass
class UIElement:
    """Base UI element."""
    element_id: str
    element_type: str = "panel"  # panel, button, text, image, bar, slot
    
    # Layout
    x: float = 0.0
    y: float = 0.0
    width: float = 100.0
    height: float = 50.0
    anchor: UIAnchor = UIAnchor.TOP_LEFT
    
    # Visual
    visible: bool = True
    alpha: float = 1.0
    color: Tuple = (50, 50, 60, 220)
    border_color: Tuple = (80, 80, 100, 255)
    border_width: float = 1.0
    
    # Text
    text: str = ""
    text_color: Tuple = (255, 255, 255, 255)
    font_size: int = 14
    text_align: str = "center"
    
    # Image/sprite
    sprite_id: str = ""
    
    # Interaction
    interactive: bool = False
    hovered: bool = False
    pressed: bool = False
    disabled: bool = False
    tooltip: str = ""
    
    # Children
    children: List["UIElement"] = field(default_factory=list)
    
    # Callbacks
    on_click: Optional[Callable] = None
    on_hover: Optional[Callable] = None
    
    def contains_point(self, px: float, py: float) -> bool:
        """Check if a point is within this element."""
        return (self.x <= px <= self.x + self.width and
                self.y <= py <= self.y + self.height)
    
    def serialize(self) -> Dict:
        return {
            "id": self.element_id,
            "type": self.element_type,
            "x": self.x, "y": self.y,
            "width": self.width, "height": self.height,
            "visible": self.visible,
            "text": self.text,
        }


@dataclass
class UIPanel:
    """A panel containing multiple UI elements."""
    panel_id: str
    title: str = ""
    
    # Layout
    x: float = 0.0
    y: float = 0.0
    width: float = 300.0
    height: float = 200.0
    anchor: UIAnchor = UIAnchor.TOP_LEFT
    
    # State
    visible: bool = True
    collapsed: bool = False
    draggable: bool = False
    
    # Visual
    background_color: Tuple = (30, 32, 40, 240)
    border_color: Tuple = (60, 65, 80, 255)
    header_color: Tuple = (40, 45, 55, 255)
    
    # Elements
    elements: Dict[str, UIElement] = field(default_factory=dict)
    
    def add_element(self, element: UIElement):
        self.elements[element.element_id] = element
    
    def get_element(self, element_id: str) -> Optional[UIElement]:
        return self.elements.get(element_id)
    
    def remove_element(self, element_id: str):
        self.elements.pop(element_id, None)


class UIManager:
    """
    Manages all UI panels and handles interactions.
    
    Layout:
    ┌─────────────────────────────────────────┐
    │  [Player Info] [Phase Timer] [Scoreboard]│  <- Top bar
    │                                         │
    │         [Game Board Area]               │  <- Board
    │                                         │
    │  [Bench: 9 slots]                       │  <- Bench
    │  [Shop: 5 units] [Gold] [Level] [Lock]  │  <- Bottom bar
    └─────────────────────────────────────────┘
    """

    def __init__(self, screen_width: int = 1920, screen_height: int = 1080):
        self.screen_width = screen_width
        self.screen_height = screen_height
        
        # Panels
        self._panels: Dict[str, UIPanel] = {}
        
        # Event handlers
        self._event_handlers: Dict[str, List[Callable]] = {}
        
        # Drag state
        self._dragging: Optional[str] = None
        self._drag_offset: Tuple[float, float] = (0, 0)
        
        # Tooltip
        self._active_tooltip: Optional[UIElement] = None
        
        # Initialize default panels
        self._create_default_layout()

    def _create_default_layout(self):
        """Create the default UI layout."""
        # Top bar - player info
        self.create_panel("top_bar", x=0, y=0, 
                         width=self.screen_width, height=60,
                         title="")
        
        # Phase timer
        self.create_panel("phase_timer", 
                         x=self.screen_width // 2 - 60, y=5,
                         width=120, height=50, title="Phase")
        
        # Shop panel (bottom)
        self.create_panel("shop", 
                         x=200, y=self.screen_height - 100,
                         width=800, height=90, title="Shop")
        
        # Gold/Level display
        self.create_panel("economy", 
                         x=self.screen_width - 250, y=self.screen_height - 100,
                         width=240, height=90, title="")
        
        # Unit info tooltip
        self.create_panel("unit_tooltip",
                         x=0, y=0, width=250, height=300,
                         title="Unit Info")
        self._panels["unit_tooltip"].visible = False
        
        # Combat results
        self.create_panel("combat_results",
                         x=self.screen_width // 2 - 150, y=self.screen_height // 2 - 100,
                         width=300, height=200, title="Combat Results")
        self._panels["combat_results"].visible = False
        
        # Scoreboard (all players)
        self.create_panel("scoreboard",
                         x=self.screen_width - 220, y=70,
                         width=210, height=400, title="Players")

    def create_panel(self, panel_id: str, x: float = 0, y: float = 0,
                     width: float = 300, height: float = 200,
                     title: str = "") -> UIPanel:
        """Create a new UI panel."""
        panel = UIPanel(
            panel_id=panel_id,
            title=title,
            x=x, y=y,
            width=width, height=height,
        )
        self._panels[panel_id] = panel
        return panel

    def get_panel(self, panel_id: str) -> Optional[UIPanel]:
        return self._panels.get(panel_id)

    def show_panel(self, panel_id: str):
        panel = self._panels.get(panel_id)
        if panel:
            panel.visible = True

    def hide_panel(self, panel_id: str):
        panel = self._panels.get(panel_id)
        if panel:
            panel.visible = False

    # --- State Updates ---

    def update_shop(self, shop_data: Dict):
        """Update shop panel with current shop state."""
        panel = self._panels.get("shop")
        if not panel:
            return
        
        # Clear old shop elements
        panel.elements.clear()
        
        slots = shop_data.get("slots", [])
        for i, unit_config_id in enumerate(slots):
            element = UIElement(
                element_id=f"shop_slot_{i}",
                element_type="slot",
                x=panel.x + 10 + i * 150,
                y=panel.y + 10,
                width=140,
                height=70,
                interactive=True,
                text=unit_config_id or "",
                sprite_id=f"unit_{unit_config_id}" if unit_config_id else "",
            )
            panel.add_element(element)

    def update_player_info(self, player_data: Dict):
        """Update player info display."""
        panel = self._panels.get("economy")
        if not panel:
            return
        
        panel.elements.clear()
        
        # Gold
        panel.add_element(UIElement(
            element_id="gold_text",
            element_type="text",
            x=panel.x + 10, y=panel.y + 10,
            text=f"Gold: {player_data.get('gold', 0)}",
            text_color=(255, 215, 0, 255),
            font_size=18,
        ))
        
        # Level
        panel.add_element(UIElement(
            element_id="level_text",
            element_type="text",
            x=panel.x + 10, y=panel.y + 35,
            text=f"Level: {player_data.get('level', 1)} ({player_data.get('xp', 0)}/{player_data.get('xp_to_next', 2)} XP)",
            font_size=14,
        ))
        
        # Health
        panel.add_element(UIElement(
            element_id="health_text",
            element_type="text",
            x=panel.x + 10, y=panel.y + 55,
            text=f"HP: {player_data.get('health', 100)}",
            text_color=(255, 100, 100, 255) if player_data.get('health', 100) < 30 else (200, 200, 200, 255),
            font_size=14,
        ))

    def update_phase_timer(self, phase: str, time_remaining: float):
        """Update phase timer display."""
        panel = self._panels.get("phase_timer")
        if not panel:
            return
        
        panel.elements.clear()
        panel.add_element(UIElement(
            element_id="phase_name",
            element_type="text",
            x=panel.x + 10, y=panel.y + 5,
            text=phase.upper(),
            font_size=12,
            text_color=(180, 180, 200, 255),
        ))
        panel.add_element(UIElement(
            element_id="phase_time",
            element_type="text",
            x=panel.x + 30, y=panel.y + 22,
            text=f"{int(time_remaining)}s",
            font_size=24,
            text_color=(255, 255, 255, 255),
        ))

    def update_scoreboard(self, players: List[Dict]):
        """Update the scoreboard with all players' status."""
        panel = self._panels.get("scoreboard")
        if not panel:
            return
        
        panel.elements.clear()
        
        # Sort by health (alive first)
        sorted_players = sorted(players, key=lambda p: -p.get("health", 0))
        
        for i, player in enumerate(sorted_players):
            is_alive = player.get("health", 0) > 0
            color = (200, 200, 200, 255) if is_alive else (100, 100, 100, 150)
            
            panel.add_element(UIElement(
                element_id=f"player_{i}",
                element_type="text",
                x=panel.x + 10, y=panel.y + 30 + i * 40,
                width=190, height=35,
                text=f"{player.get('name', '???')} - {player.get('health', 0)} HP",
                text_color=color,
                font_size=13,
            ))

    def show_combat_results(self, winner: str, loser: str, damage: int):
        """Show combat results popup."""
        panel = self._panels.get("combat_results")
        if not panel:
            return
        
        panel.elements.clear()
        panel.visible = True
        
        panel.add_element(UIElement(
            element_id="result_text",
            element_type="text",
            x=panel.x + 50, y=panel.y + 50,
            text=f"Winner: {winner}",
            font_size=20,
            text_color=(100, 255, 100, 255),
        ))
        panel.add_element(UIElement(
            element_id="damage_text",
            element_type="text",
            x=panel.x + 50, y=panel.y + 90,
            text=f"Damage to {loser}: {damage}",
            font_size=16,
            text_color=(255, 100, 100, 255),
        ))

    # --- Event Handling ---

    def handle_click(self, x: float, y: float) -> Optional[UIEvent]:
        """Handle a mouse click. Returns event if hit a UI element."""
        for panel in reversed(list(self._panels.values())):
            if not panel.visible:
                continue
            
            for element in panel.elements.values():
                if element.interactive and element.contains_point(x, y):
                    event = UIEvent(
                        event_type=UIEventType.CLICK,
                        element_id=element.element_id,
                        x=x, y=y,
                    )
                    if element.on_click:
                        element.on_click(event)
                    return event
        return None

    def handle_hover(self, x: float, y: float) -> Optional[UIElement]:
        """Handle mouse hover. Returns hovered element."""
        for panel in self._panels.values():
            if not panel.visible:
                continue
            for element in panel.elements.values():
                if element.contains_point(x, y):
                    element.hovered = True
                    return element
                else:
                    element.hovered = False
        return None

    # --- Rendering ---

    def get_visible_panels(self) -> List[UIPanel]:
        """Get all visible panels for rendering."""
        return [p for p in self._panels.values() if p.visible]

    def get_all_elements(self) -> List[Tuple[UIPanel, UIElement]]:
        """Get all visible elements with their panels."""
        result = []
        for panel in self._panels.values():
            if not panel.visible:
                continue
            for element in panel.elements.values():
                if element.visible:
                    result.append((panel, element))
        return result
