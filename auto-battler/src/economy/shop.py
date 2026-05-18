"""
Shop System
============
Manages the unit shop for all players.

Shop mechanics:
- 5 slots per player
- Units drawn from shared pool with weighted RNG
- Refresh: automatic each round (free) or manual (2g)
- Lock: prevents auto-refresh next round
- Tier odds based on player level

The shop is fully deterministic:
- Same RNG seed + same pool state = same shop contents
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import logging

from .unit_pool import UnitPool
from .leveling import LevelingSystem

logger = logging.getLogger(__name__)


@dataclass
class ShopConfig:
    """Shop configuration."""
    slots: int = 5  # Number of shop slots per player
    refresh_cost: int = 2
    auto_refresh_on_round: bool = True


@dataclass
class PlayerShop:
    """Shop state for one player."""
    slots: List[Optional[str]] = field(default_factory=lambda: [None] * 5)
    locked: bool = False
    
    def clear(self):
        self.slots = [None] * len(self.slots)
    
    def is_slot_empty(self, index: int) -> bool:
        return index < len(self.slots) and self.slots[index] is None
    
    def get_unit(self, index: int) -> Optional[str]:
        if 0 <= index < len(self.slots):
            return self.slots[index]
        return None
    
    def remove_unit(self, index: int) -> Optional[str]:
        """Remove and return unit from slot."""
        if 0 <= index < len(self.slots):
            unit = self.slots[index]
            self.slots[index] = None
            return unit
        return None


class ShopSystem:
    """
    Manages shops for all players.
    
    Integrates with:
    - UnitPool (draws from shared pool)
    - LevelingSystem (tier odds based on level)
    - GoldSystem (refresh costs gold)
    """

    def __init__(self, unit_pool: UnitPool, leveling: LevelingSystem,
                 config: Optional[ShopConfig] = None):
        self.config = config or ShopConfig()
        self.unit_pool = unit_pool
        self.leveling = leveling
        
        # Player shops
        self._shops: Dict[str, PlayerShop] = {}
        
        # RNG state (for determinism)
        self._rng_counter: int = 0
        self._rng_seed: int = 0

    def set_seed(self, seed: int):
        """Set RNG seed for deterministic shop rolls."""
        self._rng_seed = seed
        self._rng_counter = 0

    def _next_rng(self) -> int:
        """Generate next deterministic random number."""
        self._rng_counter += 1
        # LCG for determinism
        value = (self._rng_seed * 6364136223846793005 + self._rng_counter * 1442695040888963407)
        return abs(value) & 0x7FFFFFFF

    def initialize_player(self, player_id: str):
        """Create shop for a player."""
        self._shops[player_id] = PlayerShop(slots=[None] * self.config.slots)

    def get_shop(self, player_id: str) -> Optional[PlayerShop]:
        """Get a player's shop state."""
        return self._shops.get(player_id)

    def get_shop_contents(self, player_id: str) -> List[Optional[str]]:
        """Get the config_ids in a player's shop."""
        shop = self._shops.get(player_id)
        return shop.slots.copy() if shop else []

    # --- Shop Operations ---

    def refresh_shop(self, player_id: str) -> List[Optional[str]]:
        """
        Refresh a player's shop with new units.
        Returns the new shop contents.
        
        This does NOT handle gold cost - caller must check/spend gold first.
        """
        shop = self._shops.get(player_id)
        if not shop:
            return []
        
        if shop.locked:
            shop.locked = False  # Unlock on manual refresh
        
        # Return current shop units to pool (units not bought stay in pool)
        for i, config_id in enumerate(shop.slots):
            if config_id:
                self.unit_pool.return_to_pool(config_id, 1)
                shop.slots[i] = None
        
        # Roll new units
        for i in range(self.config.slots):
            unit = self._roll_unit(player_id)
            if unit:
                shop.slots[i] = unit
                # Take from pool
                self.unit_pool.take(unit, 1)
            else:
                shop.slots[i] = None
        
        return shop.slots.copy()

    def auto_refresh_all(self, player_ids: List[str]):
        """
        Auto-refresh all non-locked shops at round start.
        Called at the beginning of each planning phase.
        """
        for player_id in player_ids:
            shop = self._shops.get(player_id)
            if shop and not shop.locked:
                self.refresh_shop(player_id)

    def buy_unit(self, player_id: str, slot_index: int) -> Optional[str]:
        """
        Buy a unit from shop slot.
        Returns config_id of bought unit, or None if invalid.
        
        Note: Does NOT handle gold - caller checks affordability.
        The unit is already "taken" from pool when placed in shop.
        """
        shop = self._shops.get(player_id)
        if not shop:
            return None
        
        config_id = shop.remove_unit(slot_index)
        if not config_id:
            return None
        
        # Unit was already taken from pool when shop was rolled
        # No need to take again
        return config_id

    def lock_shop(self, player_id: str):
        """Lock shop to prevent auto-refresh next round."""
        shop = self._shops.get(player_id)
        if shop:
            shop.locked = True

    def unlock_shop(self, player_id: str):
        """Unlock shop."""
        shop = self._shops.get(player_id)
        if shop:
            shop.locked = False

    def is_locked(self, player_id: str) -> bool:
        """Check if player's shop is locked."""
        shop = self._shops.get(player_id)
        return shop.locked if shop else False

    # --- Unit Rolling ---

    def _roll_unit(self, player_id: str) -> Optional[str]:
        """
        Roll a single unit for a shop slot.
        
        Steps:
        1. Determine tier based on level odds
        2. Select unit from pool (weighted by remaining copies)
        """
        # Step 1: Roll tier
        tier_rng = self._next_rng()
        tier = self.leveling.select_tier(player_id, tier_rng)
        
        # Step 2: Select unit from tier (weighted by pool availability)
        unit_rng = self._next_rng()
        config_id = self.unit_pool.select_weighted(tier, unit_rng)
        
        if not config_id:
            # Tier empty, try lower tiers
            for fallback_tier in range(tier - 1, 0, -1):
                config_id = self.unit_pool.select_weighted(fallback_tier, unit_rng)
                if config_id:
                    break
        
        return config_id

    # --- Star Upgrade Detection ---

    def check_star_upgrade(self, player_units: List[Tuple[str, int]]) -> Optional[Tuple[str, int]]:
        """
        Check if a player has enough copies for a star upgrade.
        
        Args:
            player_units: List of (config_id, star_level) for all player's units
            
        Returns:
            (config_id, new_star_level) if upgrade available, None otherwise
        """
        # Count units by config_id and star level
        counts: Dict[str, Dict[int, int]] = {}
        for config_id, star_level in player_units:
            if config_id not in counts:
                counts[config_id] = {}
            counts[config_id][star_level] = counts[config_id].get(star_level, 0) + 1
        
        # Check for 3x same star level
        for config_id, star_counts in counts.items():
            for star_level, count in star_counts.items():
                if count >= 3 and star_level < 3:
                    return (config_id, star_level + 1)
        
        return None

    # --- Serialization ---

    def serialize_player(self, player_id: str) -> Dict:
        shop = self._shops.get(player_id)
        if not shop:
            return {"slots": [], "locked": False}
        return {
            "slots": shop.slots.copy(),
            "locked": shop.locked,
        }
