"""
Core Simulation Engine
======================
Authoritative server-side game simulation for the auto-battler.
Contains: Hex Grid, Game State, Game Loop
"""

from .grid import HexGrid, OffsetCoord, CubeCoord, TileType
from .state import GameState, GamePhase, PlayerState, UnitState
from .loop import GameLoop, GameCommand, CommandType, GameEvent, EventType

__all__ = [
    "HexGrid", "OffsetCoord", "CubeCoord", "TileType",
    "GameState", "GamePhase", "PlayerState", "UnitState",
    "GameLoop", "GameCommand", "CommandType", "GameEvent", "EventType",
]
