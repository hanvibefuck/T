"""
Trait/Synergy System
====================
Manages trait (synergy) definitions, activation, and bonuses.

Traits activate when enough units of the same trait are on the board.
Each trait has tiers with increasing bonuses.

Example:
  Knight (2/4/6): +15/+30/+50 armor to all Knights
  Assassin (2/4): +10%/+30% crit chance to all Assassins
  Dragon (2): All Dragons gain +50 AP

Trait types:
- STAT_BUFF: Flat stat bonus to trait holders
- PERCENT_BUFF: Percentage stat bonus
- UNIQUE_EFFECT: Special gameplay effect
- TEAM_BUFF: Bonus to entire team
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple, Any
from enum import Enum, auto
import json
import logging

logger = logging.getLogger(__name__)


class TraitBonusType(Enum):
    """Type of bonus a trait provides."""
    FLAT_HP = auto()
    FLAT_AD = auto()
    FLAT_AP = auto()
    FLAT_ARMOR = auto()
    FLAT_MR = auto()
    PERCENT_AS = auto()       # Attack speed %
    PERCENT_CRIT = auto()
    PERCENT_DAMAGE = auto()   # All damage %
    FLAT_MANA = auto()        # Starting mana
    PERCENT_LIFESTEAL = auto()
    PERCENT_SPELL_VAMP = auto()
    SHIELD_ON_COMBAT_START = auto()
    EXECUTE_THRESHOLD = auto()  # Kill below X% HP
    BURN_ON_HIT = auto()
    DODGE_CHANCE = auto()
    DAMAGE_REDUCTION = auto()


@dataclass
class TraitBonus:
    """A single bonus granted by a trait tier."""
    bonus_type: TraitBonusType
    value: float = 0.0
    target: str = "holders"  # "holders" (trait units only) or "team" (all allies)
    description: str = ""


@dataclass
class TraitTier:
    """A tier threshold for a trait."""
    required_count: int  # Units needed to activate this tier
    bonuses: List[TraitBonus] = field(default_factory=list)
    tier_name: str = ""  # e.g., "Bronze", "Silver", "Gold"
    
    def serialize(self) -> Dict:
        return {
            "count": self.required_count,
            "name": self.tier_name,
            "bonuses": [{"type": b.bonus_type.name, "value": b.value, "target": b.target} for b in self.bonuses],
        }


@dataclass
class TraitConfig:
    """Complete configuration for a trait/synergy."""
    trait_id: str
    display_name: str
    description: str = ""
    icon: str = ""
    
    # Tiers (sorted by required_count)
    tiers: List[TraitTier] = field(default_factory=list)
    
    # Metadata
    is_origin: bool = False  # Origin trait (faction)
    is_class: bool = True    # Class trait (role)
    
    @property
    def max_tier_count(self) -> int:
        return max((t.required_count for t in self.tiers), default=0)
    
    @property
    def tier_thresholds(self) -> List[int]:
        return sorted([t.required_count for t in self.tiers])
    
    def get_active_tier(self, count: int) -> Optional[TraitTier]:
        """Get the highest activated tier for a given unit count."""
        active = None
        for tier in sorted(self.tiers, key=lambda t: t.required_count):
            if count >= tier.required_count:
                active = tier
        return active
    
    def serialize(self) -> Dict:
        return {
            "trait_id": self.trait_id,
            "name": self.display_name,
            "description": self.description,
            "is_origin": self.is_origin,
            "tiers": [t.serialize() for t in self.tiers],
        }


# ============================================================
# TRAIT SYSTEM
# ============================================================

BONUS_TYPE_MAP = {
    "flat_hp": TraitBonusType.FLAT_HP,
    "flat_ad": TraitBonusType.FLAT_AD,
    "flat_ap": TraitBonusType.FLAT_AP,
    "flat_armor": TraitBonusType.FLAT_ARMOR,
    "flat_mr": TraitBonusType.FLAT_MR,
    "percent_as": TraitBonusType.PERCENT_AS,
    "percent_crit": TraitBonusType.PERCENT_CRIT,
    "percent_damage": TraitBonusType.PERCENT_DAMAGE,
    "flat_mana": TraitBonusType.FLAT_MANA,
    "percent_lifesteal": TraitBonusType.PERCENT_LIFESTEAL,
    "shield_on_combat": TraitBonusType.SHIELD_ON_COMBAT_START,
    "execute_threshold": TraitBonusType.EXECUTE_THRESHOLD,
    "dodge_chance": TraitBonusType.DODGE_CHANCE,
    "damage_reduction": TraitBonusType.DAMAGE_REDUCTION,
}


class TraitSystem:
    """
    Manages all traits, calculates active synergies, and applies bonuses.
    
    Usage:
        traits = TraitSystem()
        traits.load_from_dict(config_data)
        
        # When player's board changes:
        active = traits.calculate_active_traits(player_board_units)
        bonuses = traits.get_stat_bonuses(unit_config_id, active)
    """

    def __init__(self):
        self._traits: Dict[str, TraitConfig] = {}

    def load_from_dict(self, data: Dict[str, Any]):
        """Load trait configs from dictionary."""
        traits = data.get("traits", [])
        for trait_data in traits:
            config = self._parse_trait(trait_data)
            if config:
                self._traits[config.trait_id] = config

    def load_from_json(self, json_str: str):
        """Load from JSON string."""
        data = json.loads(json_str)
        self.load_from_dict(data)

    def _parse_trait(self, data: Dict) -> Optional[TraitConfig]:
        """Parse a single trait config."""
        try:
            tiers = []
            for tier_data in data.get("tiers", []):
                bonuses = []
                for bonus_data in tier_data.get("bonuses", []):
                    bonus_type = BONUS_TYPE_MAP.get(bonus_data.get("type", ""), TraitBonusType.FLAT_AD)
                    bonuses.append(TraitBonus(
                        bonus_type=bonus_type,
                        value=bonus_data.get("value", 0),
                        target=bonus_data.get("target", "holders"),
                        description=bonus_data.get("description", ""),
                    ))
                tiers.append(TraitTier(
                    required_count=tier_data["count"],
                    bonuses=bonuses,
                    tier_name=tier_data.get("name", ""),
                ))
            
            return TraitConfig(
                trait_id=data["trait_id"],
                display_name=data.get("name", data["trait_id"]),
                description=data.get("description", ""),
                icon=data.get("icon", ""),
                tiers=tiers,
                is_origin=data.get("is_origin", False),
                is_class=data.get("is_class", True),
            )
        except (KeyError, TypeError) as e:
            logger.error(f"Failed to parse trait: {e}")
            return None

    # --- Trait Calculations ---

    def calculate_active_traits(self, board_unit_traits: List[List[str]]) -> Dict[str, int]:
        """
        Calculate which traits are active and at what count.
        
        Args:
            board_unit_traits: List of trait lists for each unit on board
                              e.g., [["Knight", "Dragon"], ["Knight", "Assassin"]]
        
        Returns:
            Dict of trait_id -> count of unique units with that trait
        """
        trait_counts: Dict[str, int] = {}
        for unit_traits in board_unit_traits:
            for trait in unit_traits:
                trait_counts[trait] = trait_counts.get(trait, 0) + 1
        return trait_counts

    def get_active_tiers(self, trait_counts: Dict[str, int]) -> Dict[str, TraitTier]:
        """
        Get the active tier for each trait based on counts.
        
        Returns:
            Dict of trait_id -> active TraitTier (or None if not enough units)
        """
        active = {}
        for trait_id, count in trait_counts.items():
            config = self._traits.get(trait_id)
            if config:
                tier = config.get_active_tier(count)
                if tier:
                    active[trait_id] = tier
        return active

    def get_stat_bonuses_for_unit(self, unit_traits: List[str],
                                   active_tiers: Dict[str, TraitTier]) -> Dict[str, float]:
        """
        Calculate total stat bonuses for a specific unit based on active traits.
        
        Args:
            unit_traits: Traits this unit has
            active_tiers: Currently active trait tiers
            
        Returns:
            Dict of stat_name -> bonus value
        """
        bonuses: Dict[str, float] = {}
        
        for trait_id, tier in active_tiers.items():
            for bonus in tier.bonuses:
                # Check if this unit benefits
                applies = False
                if bonus.target == "holders":
                    applies = trait_id in unit_traits
                elif bonus.target == "team":
                    applies = True
                
                if applies:
                    key = bonus.bonus_type.name.lower()
                    bonuses[key] = bonuses.get(key, 0) + bonus.value
        
        return bonuses

    # --- Queries ---

    def get_trait(self, trait_id: str) -> Optional[TraitConfig]:
        return self._traits.get(trait_id)

    def get_all_traits(self) -> Dict[str, TraitConfig]:
        return dict(self._traits)

    def get_origins(self) -> List[TraitConfig]:
        return [t for t in self._traits.values() if t.is_origin]

    def get_classes(self) -> List[TraitConfig]:
        return [t for t in self._traits.values() if t.is_class]

    @property
    def count(self) -> int:
        return len(self._traits)

    def serialize_active(self, trait_counts: Dict[str, int]) -> List[Dict]:
        """Serialize active traits for UI display."""
        result = []
        for trait_id, count in trait_counts.items():
            config = self._traits.get(trait_id)
            if not config:
                continue
            tier = config.get_active_tier(count)
            result.append({
                "trait_id": trait_id,
                "name": config.display_name,
                "count": count,
                "thresholds": config.tier_thresholds,
                "active_tier": tier.tier_name if tier else None,
                "is_active": tier is not None,
            })
        result.sort(key=lambda x: (-int(x["is_active"]), x["name"]))
        return result
