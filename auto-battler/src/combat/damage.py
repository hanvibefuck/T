"""
Damage Calculation System
=========================
Deterministic damage calculation with armor/MR mitigation, crits, and modifiers.

Formula:
  Physical: raw_damage * 100 / (100 + armor)
  Magical:  raw_damage * 100 / (100 + magic_resist)
  True:     raw_damage (no mitigation)

Critical hits multiply raw damage before mitigation.
All calculations use integer math for determinism (fixed-point where needed).
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import List, Optional, Dict, Tuple
import math


class DamageType(Enum):
    PHYSICAL = auto()
    MAGICAL = auto()
    TRUE = auto()
    MIXED = auto()  # For abilities that deal both phys + magic


class DamageSource(Enum):
    AUTO_ATTACK = auto()
    ABILITY = auto()
    ITEM = auto()
    STATUS_EFFECT = auto()  # DoTs, burns, etc.
    ENVIRONMENTAL = auto()


@dataclass
class DamageModifier:
    """A modifier that affects damage calculation."""
    name: str
    multiplier: float = 1.0  # Multiplicative (1.0 = no change)
    flat_bonus: int = 0       # Added after multiplier
    source: str = ""          # What applied this modifier

    def apply(self, damage: int) -> int:
        return int(damage * self.multiplier) + self.flat_bonus


@dataclass
class DamageInstance:
    """
    Represents a single instance of damage to be calculated.
    Created by the attacker, processed by DamageCalculator.
    """
    source_unit_id: str
    target_unit_id: str
    raw_amount: int
    damage_type: DamageType
    damage_source: DamageSource
    is_critical: bool = False
    crit_multiplier: float = 1.5
    
    # Modifiers applied before mitigation
    pre_mitigation_modifiers: List[DamageModifier] = field(default_factory=list)
    # Modifiers applied after mitigation
    post_mitigation_modifiers: List[DamageModifier] = field(default_factory=list)
    
    # Flags
    can_be_blocked: bool = True
    can_be_dodged: bool = True
    ignores_armor: bool = False  # Armor penetration
    armor_reduction_flat: int = 0
    armor_reduction_percent: float = 0.0
    
    # Result (filled after calculation)
    final_damage: int = 0
    damage_mitigated: int = 0
    was_dodged: bool = False
    was_blocked: bool = False


@dataclass
class DamageResult:
    """Final result of damage calculation."""
    instance: DamageInstance
    actual_damage: int
    overkill: int  # Damage beyond lethal
    target_died: bool
    damage_mitigated: int
    effective_armor: int  # After penetration


class DamageCalculator:
    """
    Deterministic damage calculator.
    
    All calculations avoid floating-point where possible.
    Uses integer division with rounding rules for consistency.
    """

    @staticmethod
    def calculate_mitigation(raw_damage: int, armor: int, 
                              armor_pen_flat: int = 0, 
                              armor_pen_percent: float = 0.0) -> Tuple[int, int]:
        """
        Calculate damage after armor/MR mitigation.
        
        Returns (mitigated_damage, damage_blocked).
        
        Formula: damage = raw * 100 / (100 + effective_armor)
        Effective armor = (armor - flat_pen) * (1 - percent_pen)
        Minimum effective armor = 0 (no negative armor unless intended)
        """
        # Apply armor penetration
        effective_armor = armor - armor_pen_flat
        effective_armor = int(effective_armor * (1.0 - armor_pen_percent))
        effective_armor = max(0, effective_armor)
        
        if effective_armor <= 0:
            return raw_damage, 0
        
        # Integer math: damage = raw * 100 / (100 + armor)
        mitigated = (raw_damage * 100) // (100 + effective_armor)
        blocked = raw_damage - mitigated
        
        return max(1, mitigated), blocked  # Minimum 1 damage

    @staticmethod
    def calculate_crit(base_damage: int, crit_multiplier: float) -> int:
        """Apply critical hit multiplier."""
        return int(base_damage * crit_multiplier)

    def process_damage(self, instance: DamageInstance, 
                       target_armor: int, target_mr: int,
                       target_current_hp: int) -> DamageResult:
        """
        Process a complete damage instance.
        
        Steps:
        1. Apply critical hit
        2. Apply pre-mitigation modifiers
        3. Calculate mitigation based on damage type
        4. Apply post-mitigation modifiers
        5. Clamp and return result
        """
        damage = instance.raw_amount
        
        # Step 1: Critical hit
        if instance.is_critical:
            damage = self.calculate_crit(damage, instance.crit_multiplier)
        
        # Step 2: Pre-mitigation modifiers
        for mod in instance.pre_mitigation_modifiers:
            damage = mod.apply(damage)
        damage = max(0, damage)
        
        # Step 3: Mitigation based on damage type
        effective_armor = 0
        damage_blocked = 0
        
        if instance.damage_type == DamageType.PHYSICAL and not instance.ignores_armor:
            damage, damage_blocked = self.calculate_mitigation(
                damage, target_armor,
                instance.armor_reduction_flat,
                instance.armor_reduction_percent
            )
            effective_armor = target_armor
            
        elif instance.damage_type == DamageType.MAGICAL and not instance.ignores_armor:
            damage, damage_blocked = self.calculate_mitigation(
                damage, target_mr,
                instance.armor_reduction_flat,
                instance.armor_reduction_percent
            )
            effective_armor = target_mr
            
        elif instance.damage_type == DamageType.TRUE:
            pass  # No mitigation
            
        elif instance.damage_type == DamageType.MIXED:
            # Split 50/50 physical/magical
            phys_raw = damage // 2
            magic_raw = damage - phys_raw
            phys_dmg, phys_blocked = self.calculate_mitigation(phys_raw, target_armor)
            magic_dmg, magic_blocked = self.calculate_mitigation(magic_raw, target_mr)
            damage = phys_dmg + magic_dmg
            damage_blocked = phys_blocked + magic_blocked
        
        # Step 4: Post-mitigation modifiers
        for mod in instance.post_mitigation_modifiers:
            damage = mod.apply(damage)
        
        # Step 5: Clamp
        damage = max(1, damage)  # Minimum 1 damage always
        overkill = max(0, damage - target_current_hp)
        target_died = damage >= target_current_hp
        
        # Fill instance result
        instance.final_damage = damage
        instance.damage_mitigated = damage_blocked
        
        return DamageResult(
            instance=instance,
            actual_damage=damage,
            overkill=overkill,
            target_died=target_died,
            damage_mitigated=damage_blocked,
            effective_armor=effective_armor,
        )


# ============================================================
# ATTACK SPEED & AUTO-ATTACK TIMING
# ============================================================

class AttackTimer:
    """
    Manages auto-attack timing for a unit.
    Uses fixed-point accumulator for determinism.
    
    Attack speed formula:
      attacks_per_second = base_attack_speed * (1 + bonus_attack_speed)
      time_between_attacks = 1.0 / attacks_per_second
    """

    def __init__(self, base_attack_speed: float = 0.7):
        self.base_attack_speed = base_attack_speed
        self.bonus_attack_speed = 0.0
        self._accumulator: int = 0  # Fixed-point (x1000)
        self._attack_threshold: int = 1000  # 1.0 in fixed-point

    @property
    def effective_attack_speed(self) -> float:
        return self.base_attack_speed * (1.0 + self.bonus_attack_speed)

    @property
    def time_between_attacks(self) -> float:
        aps = self.effective_attack_speed
        if aps <= 0:
            return float('inf')
        return 1.0 / aps

    def update(self, delta_time: float) -> bool:
        """
        Advance the attack timer. Returns True if an attack should fire.
        Uses fixed-point math for determinism.
        """
        # Convert to fixed-point increment
        increment = int(self.effective_attack_speed * delta_time * 1000)
        self._accumulator += increment
        
        if self._accumulator >= self._attack_threshold:
            self._accumulator -= self._attack_threshold
            return True
        return False

    def reset(self):
        """Reset timer (e.g., on target change with attack delay)."""
        self._accumulator = 0

    def set_bonus(self, bonus: float):
        """Set bonus attack speed (from items, buffs, etc.)."""
        self.bonus_attack_speed = bonus
