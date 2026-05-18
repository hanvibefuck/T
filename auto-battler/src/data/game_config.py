"""
Game Configuration
==================
Master game configuration and balance tuning.
All global game parameters in one place for easy tuning.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any
import json
import logging

logger = logging.getLogger(__name__)


@dataclass
class BalanceConfig:
    """Balance tuning parameters."""
    # Economy
    base_income: int = 5
    interest_rate: int = 10  # Gold per 1 interest
    max_interest: int = 5
    xp_per_round: int = 2
    xp_buy_cost: int = 4
    xp_buy_amount: int = 4
    shop_refresh_cost: int = 2
    starting_gold: int = 0
    
    # Combat
    base_player_damage: int = 2  # Min damage to player on loss
    combat_timeout_seconds: float = 45.0
    mana_per_attack: int = 10
    mana_per_hit: int = 10
    
    # Board
    grid_width: int = 7
    grid_height: int = 8
    max_bench_size: int = 9
    
    # Game flow
    planning_phase_duration: float = 30.0
    carousel_duration: float = 15.0
    max_players: int = 8
    pve_rounds: List[int] = field(default_factory=lambda: [1, 2, 3])
    
    # Unit pool
    pool_sizes: Dict[int, int] = field(default_factory=lambda: {
        1: 29, 2: 22, 3: 18, 4: 12, 5: 10
    })
    
    # Level
    max_level: int = 9
    xp_table: List[int] = field(default_factory=lambda: [0, 2, 2, 6, 10, 20, 36, 56, 80])
    
    # Shop odds by level: [tier1%, tier2%, tier3%, tier4%, tier5%]
    shop_odds: Dict[int, List[int]] = field(default_factory=lambda: {
        1: [100, 0, 0, 0, 0],
        2: [100, 0, 0, 0, 0],
        3: [75, 25, 0, 0, 0],
        4: [55, 30, 15, 0, 0],
        5: [45, 33, 20, 2, 0],
        6: [25, 40, 30, 5, 0],
        7: [19, 30, 35, 15, 1],
        8: [16, 20, 35, 25, 4],
        9: [9, 15, 30, 30, 16],
    })
    
    # Star upgrade
    units_for_upgrade: int = 3  # 3 copies = upgrade
    
    # Player damage formula: base + sum(star_levels of surviving units)
    player_damage_per_star: int = 1
    player_damage_base_by_stage: Dict[int, int] = field(default_factory=lambda: {
        1: 0, 2: 2, 3: 3, 4: 5, 5: 7, 6: 9, 7: 11
    })


@dataclass
class GameConfig:
    """Complete game configuration."""
    version: str = "1.0.0"
    game_name: str = "Auto Battler"
    
    # Balance
    balance: BalanceConfig = field(default_factory=BalanceConfig)
    
    # Server
    tick_rate: int = 20
    max_concurrent_games: int = 100
    
    # Matchmaking
    mmr_default: float = 1200.0
    mmr_range_initial: float = 200.0
    mmr_range_expansion: float = 100.0
    queue_expansion_interval: float = 30.0
    
    # Networking
    heartbeat_interval: float = 5.0
    disconnect_timeout: float = 10.0
    reconnect_window: float = 120.0
    max_actions_per_second: int = 30
    
    def serialize(self) -> Dict:
        return {
            "version": self.version,
            "game_name": self.game_name,
            "tick_rate": self.tick_rate,
            "balance": {
                "base_income": self.balance.base_income,
                "max_interest": self.balance.max_interest,
                "planning_duration": self.balance.planning_phase_duration,
                "combat_timeout": self.balance.combat_timeout_seconds,
                "max_level": self.balance.max_level,
                "grid": f"{self.balance.grid_width}x{self.balance.grid_height}",
            }
        }


class GameConfigLoader:
    """
    Loads and manages game configuration.
    Supports hot-reload for balance tuning.
    """

    def __init__(self):
        self._config: GameConfig = GameConfig()
        self._loaded_from: str = ""

    @property
    def config(self) -> GameConfig:
        return self._config

    @property
    def balance(self) -> BalanceConfig:
        return self._config.balance

    def load_from_dict(self, data: Dict[str, Any]):
        """Load game config from dictionary."""
        # Version/meta
        self._config.version = data.get("version", "1.0.0")
        self._config.game_name = data.get("game_name", "Auto Battler")
        self._config.tick_rate = data.get("tick_rate", 20)
        
        # Balance
        balance_data = data.get("balance", {})
        self._config.balance = BalanceConfig(
            base_income=balance_data.get("base_income", 5),
            interest_rate=balance_data.get("interest_rate", 10),
            max_interest=balance_data.get("max_interest", 5),
            xp_per_round=balance_data.get("xp_per_round", 2),
            xp_buy_cost=balance_data.get("xp_buy_cost", 4),
            xp_buy_amount=balance_data.get("xp_buy_amount", 4),
            shop_refresh_cost=balance_data.get("shop_refresh_cost", 2),
            starting_gold=balance_data.get("starting_gold", 0),
            base_player_damage=balance_data.get("base_player_damage", 2),
            combat_timeout_seconds=balance_data.get("combat_timeout", 45.0),
            planning_phase_duration=balance_data.get("planning_duration", 30.0),
            max_players=balance_data.get("max_players", 8),
            grid_width=balance_data.get("grid_width", 7),
            grid_height=balance_data.get("grid_height", 8),
            max_level=balance_data.get("max_level", 9),
        )
        
        if "pool_sizes" in balance_data:
            self._config.balance.pool_sizes = {int(k): v for k, v in balance_data["pool_sizes"].items()}
        if "shop_odds" in balance_data:
            self._config.balance.shop_odds = {int(k): v for k, v in balance_data["shop_odds"].items()}
        if "xp_table" in balance_data:
            self._config.balance.xp_table = balance_data["xp_table"]
        
        # Server
        self._config.max_concurrent_games = data.get("max_concurrent_games", 100)
        
        # Matchmaking
        mm_data = data.get("matchmaking", {})
        self._config.mmr_default = mm_data.get("default_mmr", 1200.0)
        self._config.mmr_range_initial = mm_data.get("mmr_range", 200.0)

    def load_from_json(self, json_str: str):
        """Load from JSON string."""
        data = json.loads(json_str)
        self.load_from_dict(data)

    def load_defaults(self):
        """Load default configuration."""
        self._config = GameConfig()

    def validate(self) -> List[str]:
        """Validate configuration. Returns list of issues."""
        issues = []
        b = self._config.balance
        
        if self._config.tick_rate < 10 or self._config.tick_rate > 60:
            issues.append(f"Tick rate {self._config.tick_rate} should be 10-60")
        if b.max_players < 2 or b.max_players > 16:
            issues.append(f"Max players {b.max_players} should be 2-16")
        if b.planning_phase_duration < 5:
            issues.append("Planning phase too short (< 5s)")
        if b.combat_timeout_seconds < 10:
            issues.append("Combat timeout too short (< 10s)")
        if sum(b.shop_odds.get(1, [100])) != 100:
            issues.append("Shop odds don't sum to 100%")
        
        return issues

    def get_summary(self) -> str:
        """Get human-readable config summary."""
        b = self._config.balance
        return (
            f"=== {self._config.game_name} v{self._config.version} ===\n"
            f"Tick Rate: {self._config.tick_rate}Hz\n"
            f"Grid: {b.grid_width}x{b.grid_height}\n"
            f"Max Players: {b.max_players}\n"
            f"Max Level: {b.max_level}\n"
            f"Planning Phase: {b.planning_phase_duration}s\n"
            f"Combat Timeout: {b.combat_timeout_seconds}s\n"
            f"Economy: {b.base_income}g base, {b.max_interest}g max interest\n"
        )
