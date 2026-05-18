"""
Ability Configuration Loader
=============================
Loads ability definitions from JSON configs.

Each ability defines:
- Target type (self, current target, AOE, etc.)
- Effects (damage, CC, heal, buff)
- Scaling (AD, AP, star level)
- Timing (cast time, cooldown)
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any
import json
import logging

from ..combat.abilities import (
    Ability, AbilityEffect, AbilityEffectType, AbilityTargetType
)

logger = logging.getLogger(__name__)

# Mapping strings to enums
TARGET_TYPE_MAP = {
    "self": AbilityTargetType.SELF,
    "current_target": AbilityTargetType.CURRENT_TARGET,
    "lowest_hp_enemy": AbilityTargetType.LOWEST_HP_ENEMY,
    "highest_hp_enemy": AbilityTargetType.HIGHEST_HP_ENEMY,
    "nearest_enemy": AbilityTargetType.NEAREST_ENEMY,
    "farthest_enemy": AbilityTargetType.FARTHEST_ENEMY,
    "random_enemy": AbilityTargetType.RANDOM_ENEMY,
    "all_enemies": AbilityTargetType.ALL_ENEMIES,
    "all_allies": AbilityTargetType.ALL_ALLIES,
    "nearest_ally": AbilityTargetType.NEAREST_ALLY,
    "lowest_hp_ally": AbilityTargetType.LOWEST_HP_ALLY,
    "aoe_around_target": AbilityTargetType.AOE_AROUND_TARGET,
    "aoe_around_self": AbilityTargetType.AOE_AROUND_SELF,
}

EFFECT_TYPE_MAP = {
    "damage": AbilityEffectType.DAMAGE,
    "heal": AbilityEffectType.HEAL,
    "shield": AbilityEffectType.SHIELD,
    "stun": AbilityEffectType.STUN,
    "silence": AbilityEffectType.SILENCE,
    "root": AbilityEffectType.ROOT,
    "knockup": AbilityEffectType.KNOCKUP,
    "slow": AbilityEffectType.SLOW,
    "buff_attack_speed": AbilityEffectType.BUFF_ATTACK_SPEED,
    "buff_damage": AbilityEffectType.BUFF_DAMAGE,
    "burn_dot": AbilityEffectType.BURN_DOT,
    "mana_restore": AbilityEffectType.MANA_RESTORE,
    "execute": AbilityEffectType.EXECUTE,
    "dash": AbilityEffectType.DASH,
}


@dataclass
class AbilityConfig:
    """Parsed ability configuration."""
    ability_id: str
    name: str
    description: str = ""
    target_type: str = "current_target"
    cast_range: int = 99
    cast_time: float = 0.0
    cooldown: float = 0.0
    effects: List[Dict] = field(default_factory=list)
    
    # Star-level value overrides
    star_values: Dict[int, Dict[str, float]] = field(default_factory=dict)


class AbilityConfigLoader:
    """
    Loads ability configs from JSON and creates Ability objects.
    """

    def __init__(self):
        self._configs: Dict[str, AbilityConfig] = {}
        self._abilities: Dict[str, Ability] = {}

    def load_from_dict(self, data: Dict[str, Any]):
        """Load ability configs from dictionary."""
        abilities = data.get("abilities", [])
        for ab_data in abilities:
            config = self._parse_ability(ab_data)
            if config:
                self._configs[config.ability_id] = config
                ability = self._build_ability(config)
                self._abilities[config.ability_id] = ability

    def load_from_json(self, json_str: str):
        """Load from JSON string."""
        data = json.loads(json_str)
        self.load_from_dict(data)

    def _parse_ability(self, data: Dict) -> Optional[AbilityConfig]:
        """Parse a single ability config."""
        try:
            return AbilityConfig(
                ability_id=data["ability_id"],
                name=data.get("name", data["ability_id"]),
                description=data.get("description", ""),
                target_type=data.get("target_type", "current_target"),
                cast_range=data.get("cast_range", 99),
                cast_time=data.get("cast_time", 0.0),
                cooldown=data.get("cooldown", 0.0),
                effects=data.get("effects", []),
                star_values=data.get("star_values", {}),
            )
        except (KeyError, TypeError) as e:
            logger.error(f"Failed to parse ability: {e}")
            return None

    def _build_ability(self, config: AbilityConfig) -> Ability:
        """Build an Ability object from config."""
        # Parse target type
        target_type = TARGET_TYPE_MAP.get(config.target_type, AbilityTargetType.CURRENT_TARGET)
        
        # Parse effects
        effects = []
        for eff_data in config.effects:
            eff_type_str = eff_data.get("type", "damage")
            eff_type = EFFECT_TYPE_MAP.get(eff_type_str, AbilityEffectType.DAMAGE)
            
            effect = AbilityEffect(
                effect_type=eff_type,
                value=eff_data.get("value", 0),
                scaling_ad=eff_data.get("scaling_ad", 0.0),
                scaling_ap=eff_data.get("scaling_ap", 0.0),
                scaling_hp=eff_data.get("scaling_hp", 0.0),
                duration=eff_data.get("duration", 0.0),
                radius=eff_data.get("radius", 0),
                tick_interval=eff_data.get("tick_interval", 1.0),
                max_targets=eff_data.get("max_targets", 1),
            )
            effects.append(effect)
        
        return Ability(
            ability_id=config.ability_id,
            name=config.name,
            description=config.description,
            target_type=target_type,
            cast_range=config.cast_range,
            effects=effects,
            cast_time=config.cast_time,
            cooldown=config.cooldown,
            star_values={int(k): v for k, v in config.star_values.items()} if config.star_values else {},
        )

    # --- Queries ---

    def get(self, ability_id: str) -> Optional[Ability]:
        return self._abilities.get(ability_id)

    def get_config(self, ability_id: str) -> Optional[AbilityConfig]:
        return self._configs.get(ability_id)

    def get_all(self) -> Dict[str, Ability]:
        return dict(self._abilities)

    @property
    def count(self) -> int:
        return len(self._abilities)
