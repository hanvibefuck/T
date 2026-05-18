"""
Combat Pairing System
======================
Determines which players fight each other each round within a game.

Rules (TFT-like):
- 8 players, each fights once per round
- Can't fight same opponent twice in a row (if possible)
- Ghost army for odd player count (eliminated players)
- PvE rounds have fixed opponents

Pairing algorithms:
- Swiss-style: avoid repeat matchups, balance wins/losses
- Random: simple random pairing (fallback)
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
import logging

logger = logging.getLogger(__name__)


@dataclass
class PairingResult:
    """Result of combat pairing for a round."""
    pairings: List[Tuple[str, str]]  # (player_a_id, player_b_id)
    ghost_matchups: List[Tuple[str, str]] = field(default_factory=list)  # Player vs ghost
    is_pve_round: bool = False
    round_number: int = 0

    def get_opponent(self, player_id: str) -> Optional[str]:
        """Get a player's opponent for this round."""
        for a, b in self.pairings:
            if a == player_id:
                return b
            if b == player_id:
                return a
        for a, b in self.ghost_matchups:
            if a == player_id:
                return b  # Ghost
        return None

    def serialize(self) -> Dict:
        return {
            "pairings": [(a, b) for a, b in self.pairings],
            "ghost_matchups": [(a, b) for a, b in self.ghost_matchups],
            "is_pve": self.is_pve_round,
            "round": self.round_number,
        }


class PairingSystem:
    """
    Manages combat pairings within a game.
    
    Tracks history to avoid repeat matchups.
    Handles ghost armies for eliminated players.
    """

    def __init__(self, player_ids: List[str]):
        self._players = list(player_ids)
        self._alive_players: Set[str] = set(player_ids)
        self._eliminated_players: List[str] = []  # Ordered by elimination
        
        # History: round -> pairings
        self._history: List[PairingResult] = []
        
        # Recent opponents: player_id -> last N opponent ids
        self._recent_opponents: Dict[str, List[str]] = {pid: [] for pid in player_ids}
        
        # PvE rounds (stages): 1-1, 1-2, 1-3 are PvE
        self._pve_rounds: Set[int] = {1, 2, 3}  # First 3 rounds are PvE
        
        # RNG seed for determinism
        self._rng_seed: int = 0
        self._rng_counter: int = 0

    def set_seed(self, seed: int):
        self._rng_seed = seed

    def _next_rng(self) -> int:
        self._rng_counter += 1
        value = (self._rng_seed + self._rng_counter) * 6364136223846793005 + 1442695040888963407
        return abs(value) & 0x7FFFFFFF

    def eliminate_player(self, player_id: str):
        """Mark a player as eliminated."""
        self._alive_players.discard(player_id)
        if player_id not in self._eliminated_players:
            self._eliminated_players.append(player_id)

    def get_alive_players(self) -> List[str]:
        """Get currently alive players."""
        return [p for p in self._players if p in self._alive_players]

    # --- Pairing Generation ---

    def generate_pairings(self, round_number: int) -> PairingResult:
        """
        Generate pairings for a round.
        
        Returns PairingResult with all matchups.
        """
        # Check if PvE round
        if round_number in self._pve_rounds:
            return self._generate_pve_round(round_number)
        
        alive = self.get_alive_players()
        
        if len(alive) <= 1:
            return PairingResult(pairings=[], round_number=round_number)
        
        # Generate PvP pairings
        result = self._generate_pvp_pairings(alive, round_number)
        
        # Record history
        self._history.append(result)
        self._update_recent_opponents(result)
        
        return result

    def _generate_pve_round(self, round_number: int) -> PairingResult:
        """Generate PvE round (all players fight NPC creeps)."""
        return PairingResult(
            pairings=[],
            is_pve_round=True,
            round_number=round_number,
        )

    def _generate_pvp_pairings(self, alive_players: List[str], round_number: int) -> PairingResult:
        """
        Generate PvP pairings using Swiss-style matching.
        
        Algorithm:
        1. Shuffle players deterministically
        2. For each unmatched player, find best opponent:
           - Not recently fought
           - Similar win/loss record (if available)
        3. Handle odd count with ghost army
        """
        players = list(alive_players)
        pairings = []
        ghost_matchups = []
        
        # Deterministic shuffle
        shuffled = self._deterministic_shuffle(players)
        
        # Handle odd number of players
        ghost_player = None
        if len(shuffled) % 2 == 1:
            # Player who fights ghost = one who hasn't fought ghost recently
            ghost_player = self._select_ghost_opponent(shuffled)
            shuffled.remove(ghost_player)
        
        # Pair remaining players
        matched: Set[str] = set()
        
        for player in shuffled:
            if player in matched:
                continue
            
            # Find best opponent
            opponent = self._find_best_opponent(player, shuffled, matched)
            if opponent:
                pairings.append((player, opponent))
                matched.add(player)
                matched.add(opponent)
        
        # Handle ghost matchup
        if ghost_player:
            # Ghost uses last eliminated player's board
            ghost_id = self._get_ghost_army_id()
            ghost_matchups.append((ghost_player, ghost_id))
        
        return PairingResult(
            pairings=pairings,
            ghost_matchups=ghost_matchups,
            round_number=round_number,
        )

    def _find_best_opponent(self, player: str, all_players: List[str], 
                             matched: Set[str]) -> Optional[str]:
        """Find best opponent for a player (not recently fought, not matched)."""
        recent = self._recent_opponents.get(player, [])
        candidates = [
            p for p in all_players 
            if p != player and p not in matched
        ]
        
        if not candidates:
            return None
        
        # Prefer opponents not recently fought
        preferred = [c for c in candidates if c not in recent]
        
        if preferred:
            # Pick deterministically from preferred
            idx = self._next_rng() % len(preferred)
            return preferred[idx]
        else:
            # All have been fought recently, pick any
            idx = self._next_rng() % len(candidates)
            return candidates[idx]

    def _select_ghost_opponent(self, players: List[str]) -> str:
        """Select which player fights the ghost army."""
        # Prefer someone who hasn't fought ghost recently
        # Simple: rotate through players
        idx = self._next_rng() % len(players)
        return players[idx]

    def _get_ghost_army_id(self) -> str:
        """Get the ghost army identifier (last eliminated player)."""
        if self._eliminated_players:
            return f"ghost_{self._eliminated_players[-1]}"
        return "ghost_npc"

    def _deterministic_shuffle(self, items: List[str]) -> List[str]:
        """Deterministic Fisher-Yates shuffle."""
        result = items.copy()
        for i in range(len(result) - 1, 0, -1):
            j = self._next_rng() % (i + 1)
            result[i], result[j] = result[j], result[i]
        return result

    def _update_recent_opponents(self, result: PairingResult):
        """Update recent opponent history."""
        max_history = 3  # Remember last 3 opponents
        
        for a, b in result.pairings:
            self._recent_opponents.setdefault(a, []).append(b)
            self._recent_opponents.setdefault(b, []).append(a)
            
            # Trim history
            if len(self._recent_opponents[a]) > max_history:
                self._recent_opponents[a] = self._recent_opponents[a][-max_history:]
            if len(self._recent_opponents[b]) > max_history:
                self._recent_opponents[b] = self._recent_opponents[b][-max_history:]

    # --- Queries ---

    def get_pairing_history(self) -> List[PairingResult]:
        return self._history.copy()

    def get_last_opponent(self, player_id: str) -> Optional[str]:
        """Get who a player fought last round."""
        recent = self._recent_opponents.get(player_id, [])
        return recent[-1] if recent else None

    def serialize(self) -> Dict:
        return {
            "alive": list(self._alive_players),
            "eliminated": self._eliminated_players.copy(),
            "history_length": len(self._history),
            "recent_opponents": dict(self._recent_opponents),
        }
