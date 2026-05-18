"""
Unit Configuration Loader
=========================
Loads and validates unit definitions from JSON config files.

Each unit config defines:
- Base stats (HP, AD, AP, armor, MR, attack speed, range)
- Star scaling (how stats grow at 2-star and 3-star)
- Cost/tier
- Traits (synergies)
- Ability reference
- Visual info (sprite, model)

All runtime UnitState objects are created from these configs.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any
import json
import logging

logger = logging.getLogger(__name__)


@dataclass
class UnitStats:
    """Base stats for a unit at 1-star."""
    hp: int = 500
    mana: int = 0
    max_mana: int = 80
    attack_damage: int = 50
    ability_power: int = 0
    armor: int = 25
    magic_resist: int = 20
    attack_speed: float = 0.7
    attack_range: int = 1  # 1 = melee, 2+ = ranged
    move_speed: float = 1.5
    crit_chance: float = 0.25
    crit_damage: float = 1.5

    def scale_for_star(self, star_level: int) -> "UnitStats":
        """Create scaled stats for higher star levels."""
        # TFT-like scaling: 2-star = 1.8x HP/AD, 3-star = 3.2x HP/AD
        hp_mult = {1: 1.0, 2: 1.8, 3: 3.24}
        ad_mult = {1: 1.0, 2: 1.5, 3: 2.7}
        
        mult_hp = hp_mult.get(star_level, 1.0)
        mult_ad = ad_mult.get(star_level, 1.0)
        
        return UnitStats(
            hp=int(self.hp * mult_hp),
            mana=self.mana,
            max_mana=self.max_mana,
            attack_damage=int(self.attack_damage * mult_ad),
            ability_power=int(self.ability_power * mult_ad),
            armor=self.armor + (star_level - 1) * 5,
            magic_resist=self.magic_resist + (star_level - 1) * 5,
            attack_speed=self.attack_speed + (star_level - 1) * 0.05,
            attack_range=self.attack_range,
            move_speed=self.move_speed,
            crit_chance=self.crit_chance,
            crit_damage=self.crit_damage,
        )


@dataclass
class UnitConfig:
    """Complete configuration for a unit type."""
    config_id: str          # Unique identifier (e.g., "warrior_1")
    display_name: str       # Human-readable name
    tier: int = 1           # Cost tier (1-5)
    
    # Stats
    stats: UnitStats = field(default_factory=UnitStats)
    
    # Traits/Synergies
    traits: List[str] = field(default_factory=list)
    origin: str = ""       # Origin trait (e.g., "Dragon", "Demon")
    unit_class: str = ""   # Class trait (e.g., "Knight", "Assassin")
    
    # Ability
    ability_id: str = ""   # Reference to ability config
    
    # Visual
    sprite_id: str = ""
    model_id: str = ""
    portrait_id: str = ""
    
    # AI behavior
    ai_behavior: str = "default"  # Targeting behavior preset
    
    # Metadata
    description: str = ""
    lore: str = ""
    
    def get_stats_at_star(self, star_level: int) -> UnitStats:
        """Get scaled stats for a star level."""
        return self.stats.scale_for_star(star_level)
    
    def serialize(self) -> Dict:
        return {
            "config_id": self.config_id,
            "name": self.display_name,
            "tier": self.tier,
            "traits": self.traits,
            "origin": self.origin,
            "class": self.unit_class,
            "ability": self.ability_id,
            "stats": {
                "hp": self.stats.hp,
                "ad": self.stats.attack_damage,
                "ap": self.stats.ability_power,
                "armor": self.stats.armor,
                "mr": self.stats.magic_resist,
                "as": self.stats.attack_speed,
                "range": self.stats.attack_range,
                "mana": self.stats.max_mana,
            }
        }


class UnitConfigLoader:
    """
    Loads unit configurations from JSON data.
    Validates and provides access to all unit configs.
    """

    def __init__(self):
        self._configs: Dict[str, UnitConfig] = {}
        self._configs_by_tier: Dict[int, List[str]] = {i: [] for i in range(1, 6)}
        self._configs_by_trait: Dict[str, List[str]] = {}

    def load_from_dict(self, data: Dict[str, Any]):
        """Load configs from a dictionary (parsed JSON)."""
        units = data.get("units", [])
        for unit_data in units:
            config = self._parse_unit(unit_data)
            if config:
                self._register(config)

    def load_from_json(self, json_str: str):
        """Load configs from a JSON string."""
        data = json.loads(json_str)
        self.load_from_dict(data)

    def _parse_unit(self, data: Dict) -> Optional[UnitConfig]:
        """Parse a single unit config from dict."""
        try:
            stats_data = data.get("stats", {})
            stats = UnitStats(
                hp=stats_data.get("hp", 500),
                max_mana=stats_data.get("max_mana", stats_data.get("mana", 80)),
                attack_damage=stats_data.get("attack_damage", stats_data.get("ad", 50)),
                ability_power=stats_data.get("ability_power", stats_data.get("ap", 0)),
                armor=stats_data.get("armor", 25),
                magic_resist=stats_data.get("magic_resist", stats_data.get("mr", 20)),
                attack_speed=stats_data.get("attack_speed", stats_data.get("as", 0.7)),
                attack_range=stats_data.get("attack_range", stats_data.get("range", 1)),
                move_speed=stats_data.get("move_speed", 1.5),
                crit_chance=stats_data.get("crit_chance", 0.25),
                crit_damage=stats_data.get("crit_damage", 1.5),
            )
            
            traits = data.get("traits", [])
            origin = data.get("origin", "")
            unit_class = data.get("class", "")
            if origin and origin not in traits:
                traits.append(origin)
            if unit_class and unit_class not in traits:
                traits.append(unit_class)
            
            config = UnitConfig(
                config_id=data["config_id"],
                display_name=data.get("name", data["config_id"]),
                tier=data.get("tier", 1),
                stats=stats,
                traits=traits,
                origin=origin,
                unit_class=unit_class,
                ability_id=data.get("ability_id", ""),
                sprite_id=data.get("sprite_id", f"unit_{data['config_id']}"),
                ai_behavior=data.get("ai_behavior", "default"),
                description=data.get("description", ""),
            )
            return config
            
        except (KeyError, TypeError) as e:
            logger.error(f"Failed to parse unit config: {e}")
            return None

    def _register(self, config: UnitConfig):
        """Register a config in all lookup maps."""
        self._configs[config.config_id] = config
        self._configs_by_tier[config.tier].append(config.config_id)
        for trait in config.traits:
            if trait not in self._configs_by_trait:
                self._configs_by_trait[trait] = []
            self._configs_by_trait[trait].append(config.config_id)

    # --- Queries ---

    def get(self, config_id: str) -> Optional[UnitConfig]:
        return self._configs.get(config_id)

    def get_all(self) -> Dict[str, UnitConfig]:
        return dict(self._configs)

    def get_by_tier(self, tier: int) -> List[UnitConfig]:
        ids = self._configs_by_tier.get(tier, [])
        return [self._configs[cid] for cid in ids]

    def get_by_trait(self, trait: str) -> List[UnitConfig]:
        ids = self._configs_by_trait.get(trait, [])
        return [self._configs[cid] for cid in ids]

    def get_tiers_map(self) -> Dict[int, List[str]]:
        """Get config_ids grouped by tier (for unit pool initialization)."""
        return {tier: list(ids) for tier, ids in self._configs_by_tier.items() if ids}

    def get_all_traits(self) -> List[str]:
        return list(self._configs_by_trait.keys())

    @property
    def count(self) -> int:
        return len(self._configs)

    def validate(self) -> List[str]:
        """Validate all configs. Returns list of issues."""
        issues = []
        for cid, config in self._configs.items():
            if config.stats.hp <= 0:
                issues.append(f"{cid}: HP must be > 0")
            if config.stats.attack_speed <= 0:
                issues.append(f"{cid}: Attack speed must be > 0")
            if config.tier < 1 or config.tier > 5:
                issues.append(f"{cid}: Tier must be 1-5")
            if not config.traits:
                issues.append(f"{cid}: Should have at least one trait")
        return issues
