"""
Lobby Management
================
Handles player queuing, lobby creation, and game lifecycle.

Flow:
1. Players enter matchmaking queue
2. System groups 8 players by MMR proximity
3. Lobby created, countdown starts
4. All accept -> game starts
5. Someone declines -> return others to queue

Lobby states:
  FORMING -> READY_CHECK -> STARTING -> IN_GAME -> COMPLETED
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Optional, Set, Tuple
import time
import uuid
import logging

from .rating import RatingSystem

logger = logging.getLogger(__name__)


class LobbyState(Enum):
    FORMING = auto()        # Waiting for enough players
    READY_CHECK = auto()    # All slots filled, confirming
    STARTING = auto()       # All confirmed, loading game
    IN_GAME = auto()        # Game in progress
    COMPLETED = auto()      # Game finished
    CANCELLED = auto()      # Lobby dissolved


class QueueType(Enum):
    RANKED = auto()
    NORMAL = auto()
    CUSTOM = auto()


@dataclass
class QueueEntry:
    """A player in the matchmaking queue."""
    player_id: str
    queue_type: QueueType = QueueType.RANKED
    enter_time: float = 0.0
    mmr: float = 1200.0
    
    @property
    def wait_time(self) -> float:
        return time.time() - self.enter_time


@dataclass
class Lobby:
    """A game lobby with assigned players."""
    lobby_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    state: LobbyState = LobbyState.FORMING
    queue_type: QueueType = QueueType.RANKED
    
    # Players
    players: List[str] = field(default_factory=list)
    max_players: int = 8
    ready_players: Set[str] = field(default_factory=set)
    
    # Timing
    created_at: float = field(default_factory=time.time)
    ready_check_timeout: float = 15.0  # Seconds to accept
    ready_check_start: float = 0.0
    
    # Game reference
    game_id: Optional[str] = None
    
    # MMR info
    avg_mmr: float = 0.0
    
    @property
    def is_full(self) -> bool:
        return len(self.players) >= self.max_players
    
    @property
    def player_count(self) -> int:
        return len(self.players)
    
    @property
    def all_ready(self) -> bool:
        return len(self.ready_players) >= len(self.players)
    
    @property
    def ready_check_expired(self) -> bool:
        if self.ready_check_start <= 0:
            return False
        return (time.time() - self.ready_check_start) > self.ready_check_timeout
    
    def add_player(self, player_id: str) -> bool:
        if self.is_full or player_id in self.players:
            return False
        self.players.append(player_id)
        return True
    
    def remove_player(self, player_id: str):
        if player_id in self.players:
            self.players.remove(player_id)
        self.ready_players.discard(player_id)
    
    def mark_ready(self, player_id: str) -> bool:
        if player_id in self.players:
            self.ready_players.add(player_id)
            return True
        return False
    
    def serialize(self) -> Dict:
        return {
            "lobby_id": self.lobby_id,
            "state": self.state.name,
            "players": self.players.copy(),
            "player_count": self.player_count,
            "max_players": self.max_players,
            "ready_count": len(self.ready_players),
            "avg_mmr": round(self.avg_mmr, 1),
            "queue_type": self.queue_type.name,
        }


# ============================================================
# LOBBY MANAGER
# ============================================================

class LobbyManager:
    """
    Manages the matchmaking queue and lobby lifecycle.
    
    Responsibilities:
    - Accept/remove queue entries
    - Form lobbies from queued players
    - Handle ready checks
    - Track active lobbies/games
    """

    def __init__(self, rating_system: RatingSystem):
        self.rating_system = rating_system
        
        # Queue: ordered list of waiting players
        self._queue: Dict[str, QueueEntry] = {}
        
        # Active lobbies
        self._lobbies: Dict[str, Lobby] = {}
        
        # Player -> lobby mapping
        self._player_lobby: Dict[str, str] = {}
        
        # Config
        self.lobby_size = 8
        self.max_mmr_spread = 400  # Max MMR difference in a lobby
        self.queue_expansion_interval = 30.0  # Widen search every 30s
        self.queue_expansion_amount = 100  # Widen by 100 MMR each time

    # --- Queue Management ---

    def enter_queue(self, player_id: str, queue_type: QueueType = QueueType.RANKED) -> bool:
        """Add player to matchmaking queue."""
        if player_id in self._queue:
            return False  # Already in queue
        if player_id in self._player_lobby:
            return False  # Already in a lobby
        
        mmr = self.rating_system.get_mmr(player_id)
        entry = QueueEntry(
            player_id=player_id,
            queue_type=queue_type,
            enter_time=time.time(),
            mmr=mmr,
        )
        self._queue[player_id] = entry
        logger.info(f"Player {player_id} entered queue (MMR: {mmr:.0f})")
        return True

    def leave_queue(self, player_id: str) -> bool:
        """Remove player from queue."""
        if player_id in self._queue:
            del self._queue[player_id]
            return True
        return False

    def get_queue_position(self, player_id: str) -> Optional[int]:
        """Get estimated queue position."""
        if player_id not in self._queue:
            return None
        # Sort by enter time
        sorted_queue = sorted(self._queue.values(), key=lambda e: e.enter_time)
        for i, entry in enumerate(sorted_queue):
            if entry.player_id == player_id:
                return i + 1
        return None

    def get_queue_size(self, queue_type: Optional[QueueType] = None) -> int:
        """Get number of players in queue."""
        if queue_type:
            return sum(1 for e in self._queue.values() if e.queue_type == queue_type)
        return len(self._queue)

    # --- Lobby Formation ---

    def try_form_lobbies(self) -> List[Lobby]:
        """
        Attempt to form lobbies from queued players.
        Called periodically by the matchmaking service.
        
        Algorithm:
        1. Sort queue by MMR
        2. Slide window of 8 players
        3. If MMR spread is acceptable, form lobby
        4. Account for wait time (wider spread allowed for longer waits)
        
        Returns: List of newly formed lobbies
        """
        if len(self._queue) < self.lobby_size:
            return []
        
        formed_lobbies = []
        
        # Sort by MMR
        sorted_entries = sorted(self._queue.values(), key=lambda e: e.mmr)
        
        # Sliding window
        i = 0
        while i <= len(sorted_entries) - self.lobby_size:
            window = sorted_entries[i:i + self.lobby_size]
            
            # Check MMR spread
            mmr_spread = window[-1].mmr - window[0].mmr
            
            # Allow wider spread for players waiting longer
            max_wait = max(e.wait_time for e in window)
            allowed_spread = self.max_mmr_spread
            expansions = int(max_wait / self.queue_expansion_interval)
            allowed_spread += expansions * self.queue_expansion_amount
            
            if mmr_spread <= allowed_spread:
                # Form lobby
                lobby = self._create_lobby(window)
                if lobby:
                    formed_lobbies.append(lobby)
                    # Remove these players from sorted list
                    player_ids = {e.player_id for e in window}
                    sorted_entries = [e for e in sorted_entries if e.player_id not in player_ids]
                    # Don't increment i since list shifted
                    continue
            
            i += 1
        
        return formed_lobbies

    def _create_lobby(self, entries: List[QueueEntry]) -> Optional[Lobby]:
        """Create a lobby from queue entries."""
        lobby = Lobby(
            queue_type=entries[0].queue_type,
            max_players=self.lobby_size,
        )
        
        for entry in entries:
            lobby.add_player(entry.player_id)
            # Remove from queue
            self._queue.pop(entry.player_id, None)
            # Map player to lobby
            self._player_lobby[entry.player_id] = lobby.lobby_id
        
        # Calculate avg MMR
        lobby.avg_mmr = sum(e.mmr for e in entries) / len(entries)
        
        # Start ready check
        lobby.state = LobbyState.READY_CHECK
        lobby.ready_check_start = time.time()
        
        self._lobbies[lobby.lobby_id] = lobby
        logger.info(f"Lobby {lobby.lobby_id} formed: {len(entries)} players, avg MMR: {lobby.avg_mmr:.0f}")
        
        return lobby

    # --- Ready Check ---

    def player_ready(self, player_id: str) -> Optional[Lobby]:
        """Mark player as ready. Returns lobby if all ready."""
        lobby_id = self._player_lobby.get(player_id)
        if not lobby_id:
            return None
        
        lobby = self._lobbies.get(lobby_id)
        if not lobby or lobby.state != LobbyState.READY_CHECK:
            return None
        
        lobby.mark_ready(player_id)
        
        if lobby.all_ready:
            lobby.state = LobbyState.STARTING
            return lobby
        
        return None

    def player_decline(self, player_id: str) -> Optional[List[str]]:
        """
        Player declines ready check.
        Returns list of players returned to queue.
        """
        lobby_id = self._player_lobby.get(player_id)
        if not lobby_id:
            return None
        
        lobby = self._lobbies.get(lobby_id)
        if not lobby:
            return None
        
        # Cancel lobby, return others to queue
        returned_players = []
        for pid in lobby.players:
            if pid != player_id:
                # Re-queue other players (keep their original wait time benefit)
                mmr = self.rating_system.get_mmr(pid)
                self._queue[pid] = QueueEntry(
                    player_id=pid,
                    queue_type=lobby.queue_type,
                    enter_time=time.time() - 10,  # Small wait time credit
                    mmr=mmr,
                )
                returned_players.append(pid)
            del self._player_lobby[pid]
        
        lobby.state = LobbyState.CANCELLED
        del self._lobbies[lobby_id]
        
        return returned_players

    def check_ready_timeouts(self) -> List[Lobby]:
        """Check for expired ready checks. Returns cancelled lobbies."""
        expired = []
        for lobby_id, lobby in list(self._lobbies.items()):
            if lobby.state == LobbyState.READY_CHECK and lobby.ready_check_expired:
                # Find who didn't accept
                not_ready = [p for p in lobby.players if p not in lobby.ready_players]
                logger.info(f"Lobby {lobby_id} ready check expired. Not ready: {not_ready}")
                
                # Return ready players to queue, remove non-ready
                for pid in lobby.players:
                    if pid in lobby.ready_players:
                        mmr = self.rating_system.get_mmr(pid)
                        self._queue[pid] = QueueEntry(
                            player_id=pid,
                            queue_type=lobby.queue_type,
                            enter_time=time.time() - 5,
                            mmr=mmr,
                        )
                    self._player_lobby.pop(pid, None)
                
                lobby.state = LobbyState.CANCELLED
                expired.append(lobby)
                del self._lobbies[lobby_id]
        
        return expired

    # --- Game Lifecycle ---

    def start_game(self, lobby_id: str, game_id: str) -> bool:
        """Mark lobby as in-game."""
        lobby = self._lobbies.get(lobby_id)
        if not lobby or lobby.state != LobbyState.STARTING:
            return False
        
        lobby.state = LobbyState.IN_GAME
        lobby.game_id = game_id
        return True

    def complete_game(self, lobby_id: str):
        """Mark lobby as completed."""
        lobby = self._lobbies.get(lobby_id)
        if lobby:
            lobby.state = LobbyState.COMPLETED
            for pid in lobby.players:
                self._player_lobby.pop(pid, None)
            del self._lobbies[lobby_id]

    # --- Queries ---

    def get_lobby(self, lobby_id: str) -> Optional[Lobby]:
        return self._lobbies.get(lobby_id)

    def get_player_lobby(self, player_id: str) -> Optional[Lobby]:
        lobby_id = self._player_lobby.get(player_id)
        if lobby_id:
            return self._lobbies.get(lobby_id)
        return None

    def get_active_lobbies(self) -> List[Lobby]:
        return list(self._lobbies.values())

    def get_stats(self) -> Dict:
        return {
            "queue_size": len(self._queue),
            "active_lobbies": len(self._lobbies),
            "players_in_lobbies": len(self._player_lobby),
        }
