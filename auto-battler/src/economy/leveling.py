"""
Leveling System
===============
Manages player XP, level progression, and board size.

Level determines:
- Max units on board (level = board size)
- Shop odds (higher level = higher tier units appear)

XP Sources:
- Passive: 2 XP per round
- Purchased: 4 XP for 4 gold
- PvE bonus: sometimes extra XP

Level table (TFT-like):
  Level 2: 2 XP
  Level 3: 2 XP  (total: 4)
  Level 4: 6 XP  (total: 10)
  Level 5: 10 XP (total: 20)
  Level 6: 20 XP (total: 40)
  Level 7: 36 XP (total: 76)
  Level 8: 56 XP (total: 132)
  Level 9: 80 XP (total: 212)

Shop odds by level (% chance per slot for each tier):
  Level 1: [100, 0, 0, 0, 0]
  Level 2: [100, 0, 0, 0, 0]
  Level 3: [75, 25, 0, 0, 0]
  Level 4: [55, 30, 15, 0, 0]
  Level 5: [45, 33, 20, 2, 0]
  Level 6: [25, 40, 30, 5, 0]
  Level 7: [19, 30, 35, 15, 1]
  Level 8: [16, 20, 35, 25, 4]
  Level 9: [9, 15, 30, 30, 16]
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import logging

logger = logging.getLogger(__name__)


@dataclass
class LevelConfig:
    """Level progression configuration."""
    max_level: int = 9
    
    # XP required to reach next level (index = current_level)
    xp_table: List[int] = field(default_factory=lambda: [
        0,   # Level 1 (start)
        2,   # XP to reach level 2
        2,   # XP to reach level 3
        6,   # XP to reach level 4
        10,  # XP to reach level 5
        20,  # XP to reach level 6
        36,  # XP to reach level 7
        56,  # XP to reach level 8
        80,  # XP to reach level 9
    ])
    
    # Passive XP per round
    passive_xp: int = 2
    
    # XP purchase: cost and amount
    xp_buy_cost: int = 4
    xp_buy_amount: int = 4
    
    # Shop odds: level -> [tier1%, tier2%, tier3%, tier4%, tier5%]
    shop_odds: Dict[int, List[int]] = field(default_factory=lambda: {
        1: [100, 0, 0, 0, 0],
        2: [100, 0, 0, 0, 0],
        3: [75, 25, 0, 0, 0],
        4: [55, 30, 15, 0, 0],
        5: [45, 33, 20, 2, 0],
        6: [25, 40, 30, 5, 0],
        7: [19, 30, 35, 15, 1],
        8: [16, 20, 35, 25, 4],
        9: [9, 15, 30, 30, 16],
    })


@dataclass
class PlayerLevelState:
    """Level state for one player."""
    level: int = 1
    xp: int = 0
    xp_to_next: int = 2  # XP needed for next level


class LevelingSystem:
    """
    Manages leveling for all players.
    
    Integrates with:
    - Shop (provides tier odds based on level)
    - Board (max board size = level)
    - Economy (XP purchase costs gold)
    """

    def __init__(self, config: Optional[LevelConfig] = None):
        self.config = config or LevelConfig()
        self._players: Dict[str, PlayerLevelState] = {}

    def initialize_player(self, player_id: str, starting_level: int = 1):
        """Set up level tracking for a player."""
        state = PlayerLevelState(
            level=starting_level,
            xp=0,
            xp_to_next=self._get_xp_for_next(starting_level),
        )
        self._players[player_id] = state

    def get_level(self, player_id: str) -> int:
        """Get current level."""
        state = self._players.get(player_id)
        return state.level if state else 1

    def get_xp(self, player_id: str) -> Tuple[int, int]:
        """Get (current_xp, xp_to_next_level)."""
        state = self._players.get(player_id)
        if not state:
            return (0, 2)
        return (state.xp, state.xp_to_next)

    def get_max_board_size(self, player_id: str) -> int:
        """Board size equals level."""
        return self.get_level(player_id)

    def get_shop_odds(self, player_id: str) -> List[int]:
        """Get shop tier odds for player's current level."""
        level = self.get_level(player_id)
        return self.config.shop_odds.get(level, [100, 0, 0, 0, 0])

    # --- XP Operations ---

    def add_passive_xp(self, player_id: str) -> List[int]:
        """
        Add passive XP (called each round).
        Returns list of levels gained (usually 0 or 1).
        """
        return self._add_xp(player_id, self.config.passive_xp)

    def add_purchased_xp(self, player_id: str) -> List[int]:
        """
        Add purchased XP (4 XP for 4 gold).
        Returns list of levels gained.
        """
        return self._add_xp(player_id, self.config.xp_buy_amount)

    def add_xp(self, player_id: str, amount: int) -> List[int]:
        """Add arbitrary XP amount. Returns levels gained."""
        return self._add_xp(player_id, amount)

    def _add_xp(self, player_id: str, amount: int) -> List[int]:
        """Internal XP addition with level-up handling."""
        state = self._players.get(player_id)
        if not state:
            return []
        
        if state.level >= self.config.max_level:
            return []  # Already max level
        
        state.xp += amount
        levels_gained = []
        
        # Process level-ups
        while state.xp >= state.xp_to_next and state.level < self.config.max_level:
            state.xp -= state.xp_to_next
            state.level += 1
            levels_gained.append(state.level)
            state.xp_to_next = self._get_xp_for_next(state.level)
            logger.info(f"Player {player_id} leveled up to {state.level}")
        
        # Cap XP at max level
        if state.level >= self.config.max_level:
            state.xp = 0
            state.xp_to_next = 0
        
        return levels_gained

    def _get_xp_for_next(self, current_level: int) -> int:
        """Get XP required to reach next level from current."""
        if current_level >= self.config.max_level:
            return 0
        if current_level < len(self.config.xp_table):
            return self.config.xp_table[current_level]
        return 999  # Safety fallback

    # --- Tier Selection (for shop) ---

    def select_tier(self, player_id: str, rng_value: int) -> int:
        """
        Select a unit tier based on player level and RNG.
        Uses weighted odds from config.
        
        Args:
            player_id: Player ID
            rng_value: Deterministic random value (0-99)
            
        Returns:
            Tier (1-5)
        """
        odds = self.get_shop_odds(player_id)
        roll = rng_value % 100
        
        cumulative = 0
        for tier_index, chance in enumerate(odds):
            cumulative += chance
            if roll < cumulative:
                return tier_index + 1  # Tiers are 1-indexed
        
        return 1  # Fallback to tier 1

    # --- Serialization ---

    def serialize_player(self, player_id: str) -> Dict:
        state = self._players.get(player_id)
        if not state:
            return {"level": 1, "xp": 0, "xp_to_next": 2}
        return {
            "level": state.level,
            "xp": state.xp,
            "xp_to_next": state.xp_to_next,
        }
