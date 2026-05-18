"""
Shared Unit Pool
================
Implements the shared pool mechanic from TFT:
- All players draw from the same pool
- Each unit has a limited number of copies
- Buying depletes the pool, selling returns to pool
- Pool depletion affects shop odds

Pool sizes by tier (TFT-like):
  Tier 1: 29 copies of each champion
  Tier 2: 22 copies
  Tier 3: 18 copies
  Tier 4: 12 copies
  Tier 5: 10 copies

This system ensures:
- Contested picks are harder to 3-star
- Uncontested picks are easier to hit
- Strategic pivoting based on pool state
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
import logging

logger = logging.getLogger(__name__)


@dataclass
class PoolConfig:
    """Configuration for the unit pool."""
    # Copies per unit by tier
    copies_by_tier: Dict[int, int] = field(default_factory=lambda: {
        1: 29,
        2: 22,
        3: 18,
        4: 12,
        5: 10,
    })
    
    # Units available per tier (config_ids grouped by tier)
    units_by_tier: Dict[int, List[str]] = field(default_factory=dict)


class UnitPool:
    """
    Shared unit pool that all players draw from.
    
    Thread-safe (all operations are atomic from game loop perspective).
    Deterministic: pool state is part of game state.
    """

    def __init__(self, config: Optional[PoolConfig] = None):
        self.config = config or PoolConfig()
        
        # pool[config_id] = remaining copies
        self._pool: Dict[str, int] = {}
        
        # Tier lookup: config_id -> tier
        self._unit_tiers: Dict[str, int] = {}
        
        # Track what's been taken (for debugging)
        self._taken: Dict[str, int] = {}

    def initialize(self, units_by_tier: Dict[int, List[str]]):
        """
        Initialize the pool with all units.
        
        Args:
            units_by_tier: {tier: [config_id, ...]}
        """
        self.config.units_by_tier = units_by_tier
        self._pool.clear()
        self._unit_tiers.clear()
        self._taken.clear()
        
        for tier, unit_ids in units_by_tier.items():
            copies = self.config.copies_by_tier.get(tier, 10)
            for config_id in unit_ids:
                self._pool[config_id] = copies
                self._unit_tiers[config_id] = tier
                self._taken[config_id] = 0

    def get_available(self, config_id: str) -> int:
        """Get remaining copies of a unit in the pool."""
        return self._pool.get(config_id, 0)

    def get_tier(self, config_id: str) -> int:
        """Get the tier of a unit."""
        return self._unit_tiers.get(config_id, 1)

    def get_units_in_tier(self, tier: int) -> List[str]:
        """Get all unit config_ids in a tier."""
        return self.config.units_by_tier.get(tier, [])

    def get_available_in_tier(self, tier: int) -> List[Tuple[str, int]]:
        """Get all units with remaining copies in a tier."""
        result = []
        for config_id in self.get_units_in_tier(tier):
            available = self._pool.get(config_id, 0)
            if available > 0:
                result.append((config_id, available))
        return result

    def get_total_in_tier(self, tier: int) -> int:
        """Get total remaining copies across all units in a tier."""
        total = 0
        for config_id in self.get_units_in_tier(tier):
            total += self._pool.get(config_id, 0)
        return total

    # --- Pool Operations ---

    def take(self, config_id: str, count: int = 1) -> bool:
        """
        Take copies from the pool (when a player buys a unit).
        Returns True if successful (enough copies available).
        """
        available = self._pool.get(config_id, 0)
        if available < count:
            return False
        
        self._pool[config_id] -= count
        self._taken[config_id] = self._taken.get(config_id, 0) + count
        return True

    def return_to_pool(self, config_id: str, count: int = 1):
        """
        Return copies to the pool (when a player sells a unit).
        
        For star upgrades:
        - Selling 2-star returns 3 copies
        - Selling 3-star returns 9 copies
        """
        max_copies = self.config.copies_by_tier.get(self._unit_tiers.get(config_id, 1), 29)
        current = self._pool.get(config_id, 0)
        self._pool[config_id] = min(max_copies, current + count)
        self._taken[config_id] = max(0, self._taken.get(config_id, 0) - count)

    def take_for_star_upgrade(self, config_id: str, star_level: int) -> int:
        """
        Calculate copies needed for upgrade.
        1-star: 1 copy (already bought)
        2-star: 3 copies total (need 2 more of same 1-star)
        3-star: 9 copies total (need 6 more after having 3 for 2-star)
        
        Returns copies taken (0 if not possible).
        """
        # This is called when checking upgrade, not buying
        return 0  # Upgrades happen by combining units, not directly from pool

    def return_for_sell(self, config_id: str, star_level: int):
        """Return appropriate copies when selling a unit."""
        copies_to_return = {1: 1, 2: 3, 3: 9}
        count = copies_to_return.get(star_level, 1)
        self.return_to_pool(config_id, count)

    # --- Weighted Selection (for shop) ---

    def get_weighted_pool(self, tier: int) -> List[Tuple[str, int]]:
        """
        Get weighted list of available units in a tier.
        Weight = remaining copies (more copies = higher chance).
        
        Returns: [(config_id, weight), ...]
        """
        result = []
        for config_id in self.get_units_in_tier(tier):
            copies = self._pool.get(config_id, 0)
            if copies > 0:
                result.append((config_id, copies))
        return result

    def select_weighted(self, tier: int, rng_value: int) -> Optional[str]:
        """
        Select a unit from pool using weighted random.
        
        Args:
            tier: Tier to select from
            rng_value: Deterministic random value
            
        Returns:
            config_id of selected unit, or None if tier is empty
        """
        weighted = self.get_weighted_pool(tier)
        if not weighted:
            return None
        
        total_weight = sum(w for _, w in weighted)
        if total_weight <= 0:
            return None
        
        # Weighted selection
        target = rng_value % total_weight
        cumulative = 0
        for config_id, weight in weighted:
            cumulative += weight
            if target < cumulative:
                return config_id
        
        # Fallback (shouldn't reach here)
        return weighted[-1][0]

    # --- Serialization ---

    def serialize(self) -> Dict:
        return {
            "pool": dict(self._pool),
            "taken": dict(self._taken),
        }

    def get_pool_state(self) -> Dict[str, int]:
        """Get complete pool state (for game state snapshot)."""
        return dict(self._pool)
