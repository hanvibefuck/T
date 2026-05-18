"""
Matchmaking Module
==================
Player matching (MMR/ELO), lobby management, combat pairing within a game.
"""

from .rating import RatingSystem, PlayerRating, MatchResult
from .lobby import LobbyManager, Lobby, LobbyState
from .pairing import PairingSystem, PairingResult

__all__ = [
    "RatingSystem", "PlayerRating", "MatchResult",
    "LobbyManager", "Lobby", "LobbyState",
    "PairingSystem", "PairingResult",
]
