"""
Status Effect System
====================
Deterministic status effect management: application, stacking, ticking, expiration.

Supports:
- Duration-based effects (stuns, slows, buffs)
- Stacking effects (wound stacks, poison stacks)
- Periodic effects (DoTs, HoTs)
- Unique effects (can't stack, refreshes duration)
- Permanent effects (traits, items - no expiration)
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Optional, Set, Callable
import logging

logger = logging.getLogger(__name__)


class StatusEffectType(Enum):
    """Categories of status effects."""
    # Crowd Control
    STUN = auto()
    SILENCE = auto()  # Can't cast abilities
    DISARM = auto()   # Can't auto-attack
    ROOT = auto()     # Can't move
    BLIND = auto()    # Attacks miss
    TAUNT = auto()    # Forced to attack source
    BANISH = auto()   # Untargetable, can't act
    KNOCKUP = auto()  # Airborne (like stun but not cleansable)
    
    # Debuffs
    SLOW = auto()     # Reduced movement/attack speed
    WOUND = auto()    # Reduced healing
    ARMOR_BREAK = auto()
    MR_BREAK = auto()
    ATTACK_SPEED_SLOW = auto()
    
    # Buffs
    SHIELD = auto()
    ATTACK_SPEED_BUFF = auto()
    DAMAGE_BUFF = auto()
    ARMOR_BUFF = auto()
    MR_BUFF = auto()
    HEAL_OVER_TIME = auto()
    LIFESTEAL = auto()
    SPELL_VAMP = auto()
    INVULNERABLE = auto()
    
    # DoTs
    BURN = auto()
    POISON = auto()
    BLEED = auto()
    
    # Special
    MANA_LOCK = auto()     # Can't gain mana
    MANA_BURN = auto()     # Lose mana
    EXECUTE_THRESHOLD = auto()  # Die if HP below X%


class StackingBehavior(Enum):
    """How the effect behaves when reapplied."""
    NONE = auto()           # Only one instance, reapplication blocked
    REFRESH_DURATION = auto()  # Reset duration, keep stacks
    ADD_STACK = auto()      # Add stack, keep/refresh duration
    INDEPENDENT = auto()    # Each application is tracked separately


@dataclass
class StatusEffect:
    """A single status effect instance on a unit."""
    effect_id: str
    effect_type: StatusEffectType
    source_unit_id: str
    target_unit_id: str
    
    # Timing
    duration: float  # Total duration in seconds (-1 for permanent)
    remaining_duration: float = 0.0
    tick_interval: float = 0.0  # For periodic effects (0 = no tick)
    tick_accumulator: float = 0.0
    
    # Stacking
    stacking: StackingBehavior = StackingBehavior.REFRESH_DURATION
    current_stacks: int = 1
    max_stacks: int = 1
    
    # Values
    value: float = 0.0        # Primary value (damage per tick, slow %, etc.)
    value_per_stack: float = 0.0  # Additional value per stack
    flat_value: int = 0       # Flat bonus/reduction
    
    # Flags
    is_debuff: bool = True
    is_cleansable: bool = True
    is_expired: bool = False
    
    # Metadata
    name: str = ""
    icon: str = ""

    def __post_init__(self):
        if self.remaining_duration == 0.0:
            self.remaining_duration = self.duration

    @property
    def is_permanent(self) -> bool:
        return self.duration < 0

    @property
    def effective_value(self) -> float:
        """Total value including stacks."""
        return self.value + (self.value_per_stack * (self.current_stacks - 1))

    @property
    def is_cc(self) -> bool:
        """Is this a crowd control effect?"""
        return self.effect_type in {
            StatusEffectType.STUN, StatusEffectType.SILENCE,
            StatusEffectType.DISARM, StatusEffectType.ROOT,
            StatusEffectType.BLIND, StatusEffectType.TAUNT,
            StatusEffectType.BANISH, StatusEffectType.KNOCKUP,
        }

    @property
    def prevents_action(self) -> bool:
        """Does this effect prevent all actions?"""
        return self.effect_type in {
            StatusEffectType.STUN, StatusEffectType.BANISH,
            StatusEffectType.KNOCKUP,
        }

    @property
    def prevents_movement(self) -> bool:
        return self.effect_type in {
            StatusEffectType.STUN, StatusEffectType.ROOT,
            StatusEffectType.BANISH, StatusEffectType.KNOCKUP,
        }

    @property
    def prevents_attack(self) -> bool:
        return self.effect_type in {
            StatusEffectType.STUN, StatusEffectType.DISARM,
            StatusEffectType.BANISH, StatusEffectType.KNOCKUP,
        }

    @property
    def prevents_casting(self) -> bool:
        return self.effect_type in {
            StatusEffectType.STUN, StatusEffectType.SILENCE,
            StatusEffectType.BANISH, StatusEffectType.KNOCKUP,
        }

    def add_stack(self) -> bool:
        """Try to add a stack. Returns True if successful."""
        if self.current_stacks < self.max_stacks:
            self.current_stacks += 1
            return True
        return False

    def refresh(self):
        """Refresh duration to full."""
        self.remaining_duration = self.duration

    def serialize(self) -> Dict:
        return {
            "effect_id": self.effect_id,
            "effect_type": self.effect_type.name,
            "source": self.source_unit_id,
            "name": self.name,
            "remaining": round(self.remaining_duration, 2),
            "stacks": self.current_stacks,
            "value": self.effective_value,
            "is_debuff": self.is_debuff,
        }


# ============================================================
# STATUS EFFECT SYSTEM (Manager)
# ============================================================

@dataclass
class EffectTickResult:
    """Result of a periodic effect tick."""
    effect_id: str
    target_unit_id: str
    damage: int = 0
    healing: int = 0
    mana_change: int = 0


class StatusEffectSystem:
    """
    Manages all status effects for all units in a combat instance.
    
    Responsibilities:
    - Apply/remove effects
    - Handle stacking logic
    - Tick periodic effects
    - Track immunities
    - Provide stat modifiers
    """

    def __init__(self):
        # unit_id -> list of active effects
        self._effects: Dict[str, List[StatusEffect]] = {}
        # unit_id -> set of effect types they're immune to
        self._immunities: Dict[str, Set[StatusEffectType]] = {}
        # Counter for unique effect IDs
        self._effect_counter: int = 0

    def _generate_effect_id(self) -> str:
        self._effect_counter += 1
        return f"eff_{self._effect_counter}"

    def get_effects(self, unit_id: str) -> List[StatusEffect]:
        """Get all active effects on a unit."""
        return self._effects.get(unit_id, [])

    def has_effect_type(self, unit_id: str, effect_type: StatusEffectType) -> bool:
        """Check if unit has a specific effect type."""
        return any(e.effect_type == effect_type for e in self.get_effects(unit_id))

    def get_effect_stacks(self, unit_id: str, effect_type: StatusEffectType) -> int:
        """Get total stacks of a specific effect type."""
        total = 0
        for e in self.get_effects(unit_id):
            if e.effect_type == effect_type:
                total += e.current_stacks
        return total

    # --- Application ---

    def apply_effect(self, effect_type: StatusEffectType,
                     source_id: str, target_id: str,
                     duration: float, value: float = 0.0,
                     stacking: StackingBehavior = StackingBehavior.REFRESH_DURATION,
                     max_stacks: int = 1,
                     tick_interval: float = 0.0,
                     is_debuff: bool = True,
                     name: str = "",
                     **kwargs) -> Optional[StatusEffect]:
        """
        Apply a status effect to a unit.
        
        Handles stacking behavior:
        - NONE: Blocked if already exists
        - REFRESH_DURATION: Refreshes existing effect
        - ADD_STACK: Adds stack to existing
        - INDEPENDENT: Creates new instance
        """
        # Check immunity
        if target_id in self._immunities:
            if effect_type in self._immunities[target_id]:
                return None

        if target_id not in self._effects:
            self._effects[target_id] = []

        # Check existing effects of same type from same source
        existing = None
        for e in self._effects[target_id]:
            if e.effect_type == effect_type and e.source_unit_id == source_id:
                existing = e
                break

        if existing:
            if stacking == StackingBehavior.NONE:
                return None  # Blocked
            elif stacking == StackingBehavior.REFRESH_DURATION:
                existing.refresh()
                return existing
            elif stacking == StackingBehavior.ADD_STACK:
                existing.add_stack()
                existing.refresh()
                return existing
            # INDEPENDENT falls through to create new

        # Create new effect
        effect = StatusEffect(
            effect_id=self._generate_effect_id(),
            effect_type=effect_type,
            source_unit_id=source_id,
            target_unit_id=target_id,
            duration=duration,
            value=value,
            stacking=stacking,
            max_stacks=max_stacks,
            tick_interval=tick_interval,
            is_debuff=is_debuff,
            name=name or effect_type.name,
            **kwargs,
        )
        self._effects[target_id].append(effect)
        return effect

    def remove_effect(self, unit_id: str, effect_id: str):
        """Remove a specific effect by ID."""
        if unit_id in self._effects:
            self._effects[unit_id] = [
                e for e in self._effects[unit_id] if e.effect_id != effect_id
            ]

    def remove_effects_by_type(self, unit_id: str, effect_type: StatusEffectType):
        """Remove all effects of a type from a unit."""
        if unit_id in self._effects:
            self._effects[unit_id] = [
                e for e in self._effects[unit_id] if e.effect_type != effect_type
            ]

    def cleanse(self, unit_id: str, debuffs_only: bool = True):
        """Remove all cleansable effects (optionally only debuffs)."""
        if unit_id in self._effects:
            self._effects[unit_id] = [
                e for e in self._effects[unit_id]
                if not e.is_cleansable or (debuffs_only and not e.is_debuff)
            ]

    def clear_unit(self, unit_id: str):
        """Remove all effects from a unit (on death/removal)."""
        self._effects.pop(unit_id, None)

    # --- Immunity ---

    def add_immunity(self, unit_id: str, effect_type: StatusEffectType):
        if unit_id not in self._immunities:
            self._immunities[unit_id] = set()
        self._immunities[unit_id].add(effect_type)

    def remove_immunity(self, unit_id: str, effect_type: StatusEffectType):
        if unit_id in self._immunities:
            self._immunities[unit_id].discard(effect_type)

    # --- Tick/Update ---

    def update(self, delta_time: float) -> List[EffectTickResult]:
        """
        Update all effects: decrement durations, process ticks, remove expired.
        Returns list of tick results (damage/healing from periodic effects).
        """
        results = []
        expired_effects = []

        for unit_id, effects in self._effects.items():
            for effect in effects:
                if effect.is_permanent:
                    # Still tick periodic permanents
                    if effect.tick_interval > 0:
                        tick_result = self._process_tick(effect, delta_time)
                        if tick_result:
                            results.append(tick_result)
                    continue

                # Decrement duration
                effect.remaining_duration -= delta_time

                # Process periodic tick
                if effect.tick_interval > 0:
                    tick_result = self._process_tick(effect, delta_time)
                    if tick_result:
                        results.append(tick_result)

                # Check expiration
                if effect.remaining_duration <= 0:
                    effect.is_expired = True
                    expired_effects.append((unit_id, effect.effect_id))

        # Remove expired effects
        for unit_id, effect_id in expired_effects:
            self.remove_effect(unit_id, effect_id)

        return results

    def _process_tick(self, effect: StatusEffect, delta_time: float) -> Optional[EffectTickResult]:
        """Process periodic tick for an effect."""
        effect.tick_accumulator += delta_time
        
        if effect.tick_accumulator >= effect.tick_interval:
            effect.tick_accumulator -= effect.tick_interval
            
            result = EffectTickResult(
                effect_id=effect.effect_id,
                target_unit_id=effect.target_unit_id,
            )

            # DoT effects
            if effect.effect_type in {StatusEffectType.BURN, StatusEffectType.POISON, StatusEffectType.BLEED}:
                result.damage = int(effect.effective_value)
            
            # HoT effects
            elif effect.effect_type == StatusEffectType.HEAL_OVER_TIME:
                result.healing = int(effect.effective_value)

            # Mana burn
            elif effect.effect_type == StatusEffectType.MANA_BURN:
                result.mana_change = -int(effect.effective_value)

            return result
        
        return None

    # --- Stat Modifiers (queried by combat system) ---

    def get_attack_speed_modifier(self, unit_id: str) -> float:
        """Get total attack speed modifier from effects."""
        modifier = 0.0
        for e in self.get_effects(unit_id):
            if e.effect_type == StatusEffectType.ATTACK_SPEED_BUFF:
                modifier += e.effective_value
            elif e.effect_type == StatusEffectType.ATTACK_SPEED_SLOW:
                modifier -= e.effective_value
            elif e.effect_type == StatusEffectType.SLOW:
                modifier -= e.effective_value * 0.5  # Slow also reduces AS partially
        return modifier

    def get_armor_modifier(self, unit_id: str) -> int:
        """Get total armor modifier from effects."""
        modifier = 0
        for e in self.get_effects(unit_id):
            if e.effect_type == StatusEffectType.ARMOR_BUFF:
                modifier += int(e.effective_value)
            elif e.effect_type == StatusEffectType.ARMOR_BREAK:
                modifier -= int(e.effective_value)
        return modifier

    def get_mr_modifier(self, unit_id: str) -> int:
        """Get total MR modifier from effects."""
        modifier = 0
        for e in self.get_effects(unit_id):
            if e.effect_type == StatusEffectType.MR_BUFF:
                modifier += int(e.effective_value)
            elif e.effect_type == StatusEffectType.MR_BREAK:
                modifier -= int(e.effective_value)
        return modifier

    def get_shield_amount(self, unit_id: str) -> int:
        """Get total shield on a unit."""
        total = 0
        for e in self.get_effects(unit_id):
            if e.effect_type == StatusEffectType.SHIELD:
                total += int(e.effective_value)
        return total

    def consume_shield(self, unit_id: str, damage: int) -> int:
        """
        Consume shield before HP damage. Returns remaining damage after shield absorption.
        """
        remaining = damage
        for e in self.get_effects(unit_id):
            if e.effect_type == StatusEffectType.SHIELD and remaining > 0:
                absorbed = min(int(e.effective_value), remaining)
                e.value -= absorbed
                remaining -= absorbed
                if e.value <= 0:
                    e.is_expired = True
        
        # Clean up expired shields
        if unit_id in self._effects:
            self._effects[unit_id] = [
                e for e in self._effects[unit_id] if not e.is_expired
            ]
        
        return remaining

    def can_act(self, unit_id: str) -> bool:
        """Check if unit can perform any action."""
        return not any(e.prevents_action for e in self.get_effects(unit_id))

    def can_move(self, unit_id: str) -> bool:
        """Check if unit can move."""
        return not any(e.prevents_movement for e in self.get_effects(unit_id))

    def can_attack(self, unit_id: str) -> bool:
        """Check if unit can auto-attack."""
        return not any(e.prevents_attack for e in self.get_effects(unit_id))

    def can_cast(self, unit_id: str) -> bool:
        """Check if unit can cast abilities."""
        return not any(e.prevents_casting for e in self.get_effects(unit_id))

    def is_invulnerable(self, unit_id: str) -> bool:
        """Check if unit is invulnerable."""
        return self.has_effect_type(unit_id, StatusEffectType.INVULNERABLE)

    def get_healing_reduction(self, unit_id: str) -> float:
        """Get healing reduction from wound effects (0.0 - 1.0)."""
        for e in self.get_effects(unit_id):
            if e.effect_type == StatusEffectType.WOUND:
                return min(1.0, e.effective_value)
        return 0.0

    def serialize_unit_effects(self, unit_id: str) -> List[Dict]:
        """Serialize all effects on a unit for network transmission."""
        return [e.serialize() for e in self.get_effects(unit_id)]
