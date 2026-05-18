"""
Data Configuration Module
=========================
JSON-driven unit definitions, ability configs, trait/synergy system, and balance tuning.
All game data is loaded from config files - no hardcoded values.
"""

from .unit_configs import UnitConfigLoader, UnitConfig, UnitStats
from .ability_configs import AbilityConfigLoader, AbilityConfig
from .trait_configs import TraitSystem, TraitConfig, TraitTier
from .game_config import GameConfigLoader, GameConfig, BalanceConfig

__all__ = [
    "UnitConfigLoader", "UnitConfig", "UnitStats",
    "AbilityConfigLoader", "AbilityConfig",
    "TraitSystem", "TraitConfig", "TraitTier",
    "GameConfigLoader", "GameConfig", "BalanceConfig",
]
