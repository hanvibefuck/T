"""
Ability System
==============
Handles unit ability casting, targeting, and effects.
Abilities are cast when a unit reaches full mana.

Design:
- Abilities are defined in data configs (JSON/Lua)
- Runtime applies effects deterministically
- Supports: damage, healing, CC, buffs, summons, dashes
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import List, Optional, Dict, Callable, Tuple
import logging

from ..core.grid.hex_grid import OffsetCoord, HexGrid, offset_distance

logger = logging.getLogger(__name__)


class AbilityTargetType(Enum):
    """How the ability selects its target(s)."""
    SELF = auto()            # Caster only
    CURRENT_TARGET = auto()  # Current attack target
    LOWEST_HP_ENEMY = auto()
    HIGHEST_HP_ENEMY = auto()
    NEAREST_ENEMY = auto()
    FARTHEST_ENEMY = auto()
    RANDOM_ENEMY = auto()
    ALL_ENEMIES = auto()     # AOE all enemies
    ALL_ALLIES = auto()
    NEAREST_ALLY = auto()
    LOWEST_HP_ALLY = auto()
    AOE_AROUND_TARGET = auto()   # Area around primary target
    AOE_AROUND_SELF = auto()     # Area around caster
    LINE_FROM_SELF = auto()      # Line skillshot
    CONE_FROM_SELF = auto()      # Cone in front


class AbilityEffectType(Enum):
    """Type of effect an ability applies."""
    DAMAGE = auto()
    HEAL = auto()
    SHIELD = auto()
    STUN = auto()
    SILENCE = auto()
    ROOT = auto()
    KNOCKUP = auto()
    SLOW = auto()
    BUFF_ATTACK_SPEED = auto()
    BUFF_DAMAGE = auto()
    BUFF_ARMOR = auto()
    BURN_DOT = auto()
    MANA_RESTORE = auto()
    SUMMON = auto()
    DASH = auto()         # Move caster to target
    PULL = auto()         # Pull target to caster
    EXECUTE = auto()      # Deal bonus damage to low HP targets


@dataclass
class AbilityEffect:
    """A single effect within an ability."""
    effect_type: AbilityEffectType
    value: float = 0.0            # Base value
    scaling_ad: float = 0.0       # AD scaling ratio
    scaling_ap: float = 0.0       # AP scaling ratio
    scaling_hp: float = 0.0       # Max HP scaling
    duration: float = 0.0         # For CC/buffs/dots
    radius: int = 0               # AOE radius in hexes
    tick_interval: float = 1.0    # For DoTs
    max_targets: int = 1          # Max units affected
    
    def calculate_value(self, ad: int, ap: int, max_hp: int, star_level: int = 1) -> int:
        """Calculate final effect value with scaling and star level."""
        base = self.value
        # Star level scaling: 1x, 1.8x, 3.2x (approximate TFT scaling)
        star_multipliers = {1: 1.0, 2: 1.8, 3: 3.2}
        star_mult = star_multipliers.get(star_level, 1.0)
        
        total = (base * star_mult) + (ad * self.scaling_ad) + (ap * self.scaling_ap) + (max_hp * self.scaling_hp)
        return max(1, int(total))


@dataclass
class Ability:
    """
    Definition of a unit's ability.
    Loaded from config data, immutable during combat.
    """
    ability_id: str
    name: str
    description: str = ""
    
    # Targeting
    target_type: AbilityTargetType = AbilityTargetType.CURRENT_TARGET
    cast_range: int = 99  # Hex range (99 = unlimited)
    
    # Effects (applied in order)
    effects: List[AbilityEffect] = field(default_factory=list)
    
    # Mana cost
    mana_cost: int = 0  # Usually 0 since abilities auto-cast at full mana
    
    # Timing
    cast_time: float = 0.0  # Seconds of cast animation (unit can't act)
    cooldown: float = 0.0   # Internal cooldown after cast
    
    # Flags
    can_miss: bool = False
    is_passive: bool = False  # Passive abilities trigger on conditions
    
    # Star-level specific overrides
    star_values: Dict[int, Dict[str, float]] = field(default_factory=dict)

    def serialize(self) -> Dict:
        return {
            "ability_id": self.ability_id,
            "name": self.name,
            "target_type": self.target_type.name,
            "effects": len(self.effects),
            "cast_range": self.cast_range,
        }


# ============================================================
# ABILITY SYSTEM
# ============================================================

@dataclass
class CastResult:
    """Result of casting an ability."""
    success: bool
    caster_id: str
    ability_id: str
    targets_hit: List[str] = field(default_factory=list)
    damage_dealt: Dict[str, int] = field(default_factory=dict)  # target_id -> damage
    healing_done: Dict[str, int] = field(default_factory=dict)
    effects_applied: List[Dict] = field(default_factory=list)
    

class AbilitySystem:
    """
    Manages ability execution for all units in combat.
    
    Workflow:
    1. Unit reaches full mana
    2. System resolves targeting
    3. System applies effects in order
    4. Unit's mana resets
    """

    def __init__(self):
        # ability_id -> Ability definition
        self._abilities: Dict[str, Ability] = {}
        # unit_id -> assigned ability_id
        self._unit_abilities: Dict[str, str] = {}
        # unit_id -> cooldown remaining
        self._cooldowns: Dict[str, float] = {}
        # unit_id -> cast time remaining (casting state)
        self._casting: Dict[str, float] = {}

    def register_ability(self, ability: Ability):
        """Register an ability definition."""
        self._abilities[ability.ability_id] = ability

    def assign_ability(self, unit_id: str, ability_id: str):
        """Assign an ability to a unit."""
        self._unit_abilities[unit_id] = ability_id

    def get_unit_ability(self, unit_id: str) -> Optional[Ability]:
        """Get the ability assigned to a unit."""
        ability_id = self._unit_abilities.get(unit_id)
        if ability_id:
            return self._abilities.get(ability_id)
        return None

    def is_casting(self, unit_id: str) -> bool:
        """Check if unit is currently in cast animation."""
        return unit_id in self._casting and self._casting[unit_id] > 0

    def is_on_cooldown(self, unit_id: str) -> bool:
        """Check if unit's ability is on cooldown."""
        return self._cooldowns.get(unit_id, 0) > 0

    def can_cast(self, unit_id: str, current_mana: int, max_mana: int) -> bool:
        """Check if unit can cast their ability."""
        ability = self.get_unit_ability(unit_id)
        if not ability or ability.is_passive:
            return False
        if self.is_casting(unit_id):
            return False
        if self.is_on_cooldown(unit_id):
            return False
        if current_mana < max_mana:
            return False
        return True

    def start_cast(self, unit_id: str) -> Optional[float]:
        """
        Begin casting. Returns cast time (0 = instant).
        Unit enters casting state during cast time.
        """
        ability = self.get_unit_ability(unit_id)
        if not ability:
            return None
        
        if ability.cast_time > 0:
            self._casting[unit_id] = ability.cast_time
            return ability.cast_time
        return 0.0

    def resolve_targets(self, ability: Ability, caster_id: str,
                        caster_pos: OffsetCoord,
                        all_units: Dict[str, any],
                        grid: HexGrid,
                        rng_seed: int = 0) -> List[str]:
        """
        Resolve ability targets based on targeting type.
        
        Args:
            ability: The ability being cast
            caster_id: ID of the casting unit
            caster_pos: Position of the caster
            all_units: Dict of unit_id -> UnitState (alive units in combat)
            grid: The hex grid
            rng_seed: For deterministic random targeting
            
        Returns:
            List of target unit IDs
        """
        caster = all_units.get(caster_id)
        if not caster:
            return []

        # Separate into allies and enemies
        allies = []
        enemies = []
        for uid, unit in all_units.items():
            if uid == caster_id:
                continue
            if not unit.is_alive:
                continue
            if unit.owner_id == caster.owner_id:
                allies.append(unit)
            else:
                enemies.append(unit)

        targets = []
        target_type = ability.target_type

        if target_type == AbilityTargetType.SELF:
            targets = [caster_id]

        elif target_type == AbilityTargetType.CURRENT_TARGET:
            if caster.current_target_id and caster.current_target_id in all_units:
                targets = [caster.current_target_id]
            elif enemies:
                # Fallback to nearest
                enemies.sort(key=lambda u: offset_distance(caster_pos, u.position) if u.position else 999)
                targets = [enemies[0].unit_id]

        elif target_type == AbilityTargetType.LOWEST_HP_ENEMY:
            enemies.sort(key=lambda u: u.current_hp)
            targets = [enemies[0].unit_id] if enemies else []

        elif target_type == AbilityTargetType.HIGHEST_HP_ENEMY:
            enemies.sort(key=lambda u: -u.current_hp)
            targets = [enemies[0].unit_id] if enemies else []

        elif target_type == AbilityTargetType.NEAREST_ENEMY:
            enemies.sort(key=lambda u: offset_distance(caster_pos, u.position) if u.position else 999)
            targets = [enemies[0].unit_id] if enemies else []

        elif target_type == AbilityTargetType.FARTHEST_ENEMY:
            enemies.sort(key=lambda u: -(offset_distance(caster_pos, u.position) if u.position else 0))
            targets = [enemies[0].unit_id] if enemies else []

        elif target_type == AbilityTargetType.ALL_ENEMIES:
            targets = [u.unit_id for u in enemies]

        elif target_type == AbilityTargetType.ALL_ALLIES:
            targets = [caster_id] + [u.unit_id for u in allies]

        elif target_type == AbilityTargetType.NEAREST_ALLY:
            allies.sort(key=lambda u: offset_distance(caster_pos, u.position) if u.position else 999)
            targets = [allies[0].unit_id] if allies else [caster_id]

        elif target_type == AbilityTargetType.LOWEST_HP_ALLY:
            all_allies = [caster] + allies
            all_allies.sort(key=lambda u: u.current_hp / max(1, u.max_hp))
            targets = [all_allies[0].unit_id]

        elif target_type == AbilityTargetType.AOE_AROUND_TARGET:
            # Get primary target (current target), then expand to AOE
            primary = caster.current_target_id
            if primary and primary in all_units:
                primary_pos = all_units[primary].position
                if primary_pos:
                    radius = ability.effects[0].radius if ability.effects else 1
                    for u in enemies:
                        if u.position and offset_distance(primary_pos, u.position) <= radius:
                            targets.append(u.unit_id)

        elif target_type == AbilityTargetType.AOE_AROUND_SELF:
            radius = ability.effects[0].radius if ability.effects else 1
            for u in enemies:
                if u.position and offset_distance(caster_pos, u.position) <= radius:
                    targets.append(u.unit_id)

        elif target_type == AbilityTargetType.RANDOM_ENEMY:
            # Deterministic "random" using seed
            if enemies:
                idx = rng_seed % len(enemies)
                targets = [enemies[idx].unit_id]

        # Apply max_targets limit
        max_t = max(e.max_targets for e in ability.effects) if ability.effects else 99
        if len(targets) > max_t:
            targets = targets[:max_t]

        # Filter by range
        if ability.cast_range < 99:
            targets = [
                t for t in targets
                if t == caster_id or (
                    all_units[t].position and
                    offset_distance(caster_pos, all_units[t].position) <= ability.cast_range
                )
            ]

        return targets

    def update(self, delta_time: float):
        """Update casting states and cooldowns."""
        # Update casting timers
        finished_casting = []
        for unit_id in list(self._casting.keys()):
            self._casting[unit_id] -= delta_time
            if self._casting[unit_id] <= 0:
                finished_casting.append(unit_id)
                del self._casting[unit_id]

        # Update cooldowns
        for unit_id in list(self._cooldowns.keys()):
            self._cooldowns[unit_id] -= delta_time
            if self._cooldowns[unit_id] <= 0:
                del self._cooldowns[unit_id]

        return finished_casting

    def clear_unit(self, unit_id: str):
        """Clean up when a unit dies."""
        self._casting.pop(unit_id, None)
        self._cooldowns.pop(unit_id, None)
