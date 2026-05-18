"""
Combat System
=============
Deterministic auto-battle resolution engine.
Contains: Damage calculation, abilities, status effects, combat orchestrator.
"""

from .damage import DamageCalculator, DamageInstance, DamageType
from .abilities import AbilitySystem, Ability, AbilityEffect, AbilityTargetType
from .status_effects import StatusEffectSystem, StatusEffect, StatusEffectType
from .combat_system import CombatSystem, CombatInstance

__all__ = [
    "DamageCalculator", "DamageInstance", "DamageType",
    "AbilitySystem", "Ability", "AbilityEffect", "AbilityTargetType",
    "StatusEffectSystem", "StatusEffect", "StatusEffectType",
    "CombatSystem", "CombatInstance",
]
