"""
Target Selection & Threat System
=================================
Determines which enemy each unit should attack during combat.

Priority system (similar to TFT):
1. Current target (if still valid and in range)
2. Aggro/taunt forcing
3. Priority based on unit role/config
4. Default: nearest enemy

Threat table tracks aggro and priority modifiers.
All targeting decisions are deterministic given same state.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Optional, Set, Tuple
import logging

from ..core.grid.hex_grid import HexGrid, OffsetCoord, offset_distance
from ..core.state.game_state import UnitState

logger = logging.getLogger(__name__)


class TargetPriority(Enum):
    """Priority categories for target selection."""
    FORCED = 0       # Taunted/forced target (highest)
    PREFERRED = 1    # Preferred target type (e.g., backline divers)
    IN_RANGE = 2     # Currently in attack range
    NEAREST = 3      # Closest enemy
    FARTHEST = 4     # For abilities that target farthest
    LOWEST_HP = 5    # Lowest current HP
    HIGHEST_HP = 6   # Tank-busting
    RANDOM = 7       # Random selection


class TargetingBehavior(Enum):
    """Pre-configured targeting behaviors for unit archetypes."""
    DEFAULT = auto()       # Attack nearest enemy
    FRONTLINER = auto()    # Prefer nearest, switch rarely
    ASSASSIN = auto()      # Prefer backline (farthest from own team)
    SUPPORT = auto()       # Stay in backline, target whoever is attacking allies
    SNIPER = auto()        # Prefer lowest HP enemy in range


@dataclass
class ThreatEntry:
    """Threat tracking for a specific enemy unit."""
    target_id: str
    base_threat: float = 0.0
    bonus_threat: float = 0.0  # From taunts, items, etc.
    damage_received: int = 0    # Damage this target dealt to us
    last_hit_tick: int = 0      # When this target last hit us
    
    @property
    def total_threat(self) -> float:
        return self.base_threat + self.bonus_threat + (self.damage_received * 0.01)


@dataclass
class TargetingContext:
    """Context for making a targeting decision."""
    unit: UnitState
    unit_position: OffsetCoord
    enemies: List[UnitState]
    enemy_positions: Dict[str, OffsetCoord]
    attack_range: int
    behavior: TargetingBehavior = TargetingBehavior.DEFAULT
    forced_target: Optional[str] = None  # From taunt
    

class TargetingSystem:
    """
    Manages target selection for all units in combat.
    
    Target persistence: Units keep attacking the same target until:
    - Target dies
    - Target moves out of range (optional: depends on unit behavior)
    - A higher priority target appears (taunt)
    - Unit is an assassin type (retargets to lowest HP)
    """

    def __init__(self):
        # unit_id -> threat table
        self._threat_tables: Dict[str, Dict[str, ThreatEntry]] = {}
        # unit_id -> current target assignment
        self._assignments: Dict[str, str] = {}
        # unit_id -> targeting behavior
        self._behaviors: Dict[str, TargetingBehavior] = {}
        # unit_id -> forced target (from taunt)
        self._forced_targets: Dict[str, str] = {}
        # Tick counter for timing
        self._current_tick: int = 0

    def initialize_unit(self, unit_id: str, behavior: TargetingBehavior = TargetingBehavior.DEFAULT):
        """Set up targeting for a unit."""
        self._threat_tables[unit_id] = {}
        self._behaviors[unit_id] = behavior

    def set_forced_target(self, unit_id: str, target_id: str):
        """Force a unit to target another (taunt)."""
        self._forced_targets[unit_id] = target_id

    def clear_forced_target(self, unit_id: str):
        """Remove forced targeting."""
        self._forced_targets.pop(unit_id, None)

    def record_damage(self, unit_id: str, attacker_id: str, damage: int, tick: int):
        """Record that unit received damage from attacker (for threat)."""
        if unit_id not in self._threat_tables:
            self._threat_tables[unit_id] = {}
        
        if attacker_id not in self._threat_tables[unit_id]:
            self._threat_tables[unit_id][attacker_id] = ThreatEntry(target_id=attacker_id)
        
        entry = self._threat_tables[unit_id][attacker_id]
        entry.damage_received += damage
        entry.last_hit_tick = tick

    def get_current_target(self, unit_id: str) -> Optional[str]:
        """Get the current assigned target for a unit."""
        return self._assignments.get(unit_id)

    def select_target(self, context: TargetingContext) -> Optional[str]:
        """
        Select the best target for a unit given current context.
        
        Decision tree:
        1. Forced target (taunt) if alive and exists
        2. Current target if still valid
        3. Re-evaluate based on behavior
        """
        unit_id = context.unit.unit_id
        self._current_tick += 1

        # 1. Check forced target (taunt)
        forced = self._forced_targets.get(unit_id)
        if forced and forced in context.enemy_positions:
            # Verify target is alive
            for enemy in context.enemies:
                if enemy.unit_id == forced and enemy.is_alive:
                    self._assignments[unit_id] = forced
                    return forced

        # 2. Check current target validity
        current = self._assignments.get(unit_id)
        if current:
            target_alive = any(e.unit_id == current and e.is_alive for e in context.enemies)
            if target_alive and current in context.enemy_positions:
                # Target still valid - keep it (target persistence)
                return current

        # 3. Re-evaluate based on behavior
        new_target = self._evaluate_targets(context)
        if new_target:
            self._assignments[unit_id] = new_target
        return new_target

    def _evaluate_targets(self, context: TargetingContext) -> Optional[str]:
        """Evaluate all enemies and pick best target based on behavior."""
        if not context.enemies:
            return None

        alive_enemies = [e for e in context.enemies if e.is_alive]
        if not alive_enemies:
            return None

        behavior = context.behavior
        unit_pos = context.unit_position

        # Score each enemy
        scored_targets: List[Tuple[float, str]] = []

        for enemy in alive_enemies:
            enemy_pos = context.enemy_positions.get(enemy.unit_id)
            if not enemy_pos:
                continue
            
            distance = offset_distance(unit_pos, enemy_pos)
            score = self._score_target(context, enemy, distance, behavior)
            scored_targets.append((score, enemy.unit_id))

        if not scored_targets:
            return None

        # Sort by score (lower = better), then by unit_id for determinism
        scored_targets.sort(key=lambda x: (x[0], x[1]))
        return scored_targets[0][1]

    def _score_target(self, context: TargetingContext, enemy: UnitState,
                      distance: int, behavior: TargetingBehavior) -> float:
        """
        Score a potential target. Lower score = higher priority.
        
        Base score is distance. Behavior modifies the scoring.
        """
        score = float(distance)
        in_range = distance <= context.attack_range

        if behavior == TargetingBehavior.DEFAULT:
            # Prefer nearest, slight preference for in-range targets
            if in_range:
                score -= 0.5

        elif behavior == TargetingBehavior.FRONTLINER:
            # Strong preference for nearest enemy
            score = float(distance) * 2.0
            if in_range:
                score -= 2.0

        elif behavior == TargetingBehavior.ASSASSIN:
            # Prefer enemies far from caster (backline enemies)
            # Invert distance: farther = lower score (better)
            score = -float(distance)
            # Also prefer low HP targets
            hp_pct = enemy.current_hp / max(1, enemy.max_hp)
            score += hp_pct * 2.0

        elif behavior == TargetingBehavior.SNIPER:
            # Prefer lowest HP enemy that's in range
            hp_pct = enemy.current_hp / max(1, enemy.max_hp)
            score = hp_pct * 10.0  # HP% is primary factor
            if not in_range:
                score += 50.0  # Heavy penalty for out-of-range

        elif behavior == TargetingBehavior.SUPPORT:
            # Prefer nearest (supports typically don't actively target)
            score = float(distance)

        # Threat modifier: prefer targets that hit us recently
        unit_id = context.unit.unit_id
        threat_table = self._threat_tables.get(unit_id, {})
        if enemy.unit_id in threat_table:
            threat = threat_table[enemy.unit_id].total_threat
            score -= threat * 0.1  # Slight aggro pull

        return score

    def clear_unit(self, unit_id: str):
        """Clean up when a unit dies."""
        self._assignments.pop(unit_id, None)
        self._threat_tables.pop(unit_id, None)
        self._forced_targets.pop(unit_id, None)
        self._behaviors.pop(unit_id, None)
        
        # Remove this unit from all other threat tables
        for table in self._threat_tables.values():
            table.pop(unit_id, None)
        
        # Remove this unit as a target
        for uid in list(self._assignments.keys()):
            if self._assignments[uid] == unit_id:
                del self._assignments[uid]

    def clear_all(self):
        """Reset all targeting data."""
        self._threat_tables.clear()
        self._assignments.clear()
        self._behaviors.clear()
        self._forced_targets.clear()
