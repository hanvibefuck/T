"""
Game State Management
=====================
Central authoritative game state. All mutations go through this module.
The server is the single source of truth - clients receive snapshots/deltas.

Design principles:
- Immutable snapshots for network transmission
- State transitions are atomic
- Full state history for replay/rollback
- Deterministic: same inputs -> same outputs
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Optional, Set, Tuple
from copy import deepcopy
import time
import uuid

from ..grid.hex_grid import HexGrid, OffsetCoord


# ============================================================
# ENUMS & CONSTANTS
# ============================================================

class GamePhase(Enum):
    """Game phase state machine."""
    LOBBY = auto()          # Players joining
    PLANNING = auto()       # Place/move units, buy/sell
    COMBAT = auto()         # Auto-battle in progress
    CAROUSEL = auto()       # Shared draft (carousel round)
    POST_COMBAT = auto()    # Damage calculation, cleanup
    GAME_OVER = auto()      # Final standings


class PlayerStatus(Enum):
    ALIVE = auto()
    ELIMINATED = auto()
    DISCONNECTED = auto()


# ============================================================
# DATA STRUCTURES
# ============================================================

@dataclass
class UnitState:
    """Runtime state of a single unit on the board."""
    unit_id: str
    owner_id: str
    config_id: str  # Reference to unit config/template
    star_level: int = 1  # 1, 2, or 3 star
    
    # Position
    position: Optional[OffsetCoord] = None
    is_on_board: bool = False
    bench_slot: int = -1  # -1 if not on bench
    
    # Combat stats (runtime, modified by items/buffs)
    current_hp: int = 0
    max_hp: int = 0
    current_mana: int = 0
    max_mana: int = 0
    attack_damage: int = 0
    ability_power: int = 0
    armor: int = 0
    magic_resist: int = 0
    attack_speed: float = 0.0
    attack_range: int = 1  # In hex tiles
    move_speed: float = 1.0  # Tiles per second
    crit_chance: float = 0.25
    crit_damage: float = 1.5
    
    # Status
    is_alive: bool = True
    status_effects: List[str] = field(default_factory=list)
    items: List[str] = field(default_factory=list)  # Item IDs
    
    # Combat tracking
    total_damage_dealt: int = 0
    total_damage_taken: int = 0
    total_healing: int = 0
    kills: int = 0
    
    # Targeting
    current_target_id: Optional[str] = None
    
    def take_damage(self, amount: int, damage_type: str = "physical") -> int:
        """Apply damage after mitigation. Returns actual damage dealt."""
        if damage_type == "physical":
            mitigation = self.armor / (100 + self.armor)
        elif damage_type == "magical":
            mitigation = self.magic_resist / (100 + self.magic_resist)
        else:  # true damage
            mitigation = 0.0
        
        actual_damage = max(1, int(amount * (1 - mitigation)))
        self.current_hp = max(0, self.current_hp - actual_damage)
        self.total_damage_taken += actual_damage
        
        if self.current_hp <= 0:
            self.is_alive = False
        
        return actual_damage

    def heal(self, amount: int) -> int:
        """Heal unit. Returns actual heal amount."""
        actual_heal = min(amount, self.max_hp - self.current_hp)
        self.current_hp += actual_heal
        self.total_healing += actual_heal
        return actual_heal

    def gain_mana(self, amount: int):
        """Add mana (from attacks, taking damage, etc.)."""
        self.current_mana = min(self.max_mana, self.current_mana + amount)

    @property
    def is_full_mana(self) -> bool:
        return self.current_mana >= self.max_mana

    def serialize(self) -> Dict:
        return {
            "unit_id": self.unit_id,
            "owner_id": self.owner_id,
            "config_id": self.config_id,
            "star_level": self.star_level,
            "position": {"col": self.position.col, "row": self.position.row} if self.position else None,
            "is_on_board": self.is_on_board,
            "bench_slot": self.bench_slot,
            "current_hp": self.current_hp,
            "max_hp": self.max_hp,
            "current_mana": self.current_mana,
            "max_mana": self.max_mana,
            "attack_damage": self.attack_damage,
            "ability_power": self.ability_power,
            "armor": self.armor,
            "magic_resist": self.magic_resist,
            "attack_speed": self.attack_speed,
            "attack_range": self.attack_range,
            "is_alive": self.is_alive,
            "status_effects": self.status_effects.copy(),
            "items": self.items.copy(),
        }


@dataclass
class PlayerState:
    """State of a single player in the game."""
    player_id: str
    display_name: str
    status: PlayerStatus = PlayerStatus.ALIVE
    
    # Resources
    health: int = 100
    gold: int = 0
    level: int = 1
    xp: int = 0
    xp_to_next_level: int = 2
    
    # Win/Loss tracking
    win_streak: int = 0
    loss_streak: int = 0
    rounds_survived: int = 0
    placement: int = 0  # Final placement (1-8)
    
    # Units
    board_units: List[str] = field(default_factory=list)  # Unit IDs on board
    bench_units: List[str] = field(default_factory=list)  # Unit IDs on bench
    max_board_size: int = 1  # Based on level
    max_bench_size: int = 9
    
    # Shop
    shop_units: List[str] = field(default_factory=list)  # Config IDs in shop
    shop_locked: bool = False
    
    # Items
    item_inventory: List[str] = field(default_factory=list)
    
    # Synergies/Traits active
    active_traits: Dict[str, int] = field(default_factory=dict)  # trait_name -> count
    
    @property
    def is_alive(self) -> bool:
        return self.status == PlayerStatus.ALIVE
    
    @property
    def board_unit_count(self) -> int:
        return len(self.board_units)
    
    @property
    def can_place_unit(self) -> bool:
        return self.board_unit_count < self.max_board_size

    def add_gold(self, amount: int):
        self.gold = max(0, self.gold + amount)

    def spend_gold(self, amount: int) -> bool:
        if self.gold >= amount:
            self.gold -= amount
            return True
        return False

    def take_player_damage(self, damage: int):
        """Apply damage to player health."""
        self.health = max(0, self.health - damage)
        if self.health <= 0:
            self.status = PlayerStatus.ELIMINATED

    def serialize(self) -> Dict:
        return {
            "player_id": self.player_id,
            "display_name": self.display_name,
            "status": self.status.value,
            "health": self.health,
            "gold": self.gold,
            "level": self.level,
            "xp": self.xp,
            "xp_to_next_level": self.xp_to_next_level,
            "win_streak": self.win_streak,
            "loss_streak": self.loss_streak,
            "board_units": self.board_units.copy(),
            "bench_units": self.bench_units.copy(),
            "max_board_size": self.max_board_size,
            "shop_units": self.shop_units.copy(),
            "shop_locked": self.shop_locked,
            "active_traits": dict(self.active_traits),
            "placement": self.placement,
        }


# ============================================================
# GAME STATE
# ============================================================

@dataclass
class CombatResult:
    """Result of a combat round between two players."""
    winner_id: str
    loser_id: str
    damage_to_loser: int
    surviving_units: List[str]  # Unit IDs that survived
    combat_log: List[Dict] = field(default_factory=list)


@dataclass
class GameState:
    """
    Master game state - authoritative, server-side only.
    
    All state mutations MUST go through this class's methods.
    Direct field access is read-only for queries.
    """
    game_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    
    # Timing
    current_tick: int = 0
    tick_rate: int = 20  # Ticks per second (20Hz)
    current_round: int = 0
    current_stage: int = 1  # Stage (e.g., 1-1, 2-3, etc.)
    phase: GamePhase = GamePhase.LOBBY
    phase_timer: float = 0.0  # Seconds remaining in current phase
    
    # Players
    players: Dict[str, PlayerState] = field(default_factory=dict)
    player_order: List[str] = field(default_factory=list)  # Turn order
    
    # Units (all units in the game, keyed by unit_id)
    units: Dict[str, UnitState] = field(default_factory=dict)
    
    # Board
    grid: HexGrid = field(default_factory=HexGrid)
    
    # Combat pairings for current round
    combat_pairings: List[Tuple[str, str]] = field(default_factory=list)
    combat_results: List[CombatResult] = field(default_factory=list)
    
    # Shared unit pool (for deterministic shop)
    unit_pool: Dict[str, int] = field(default_factory=dict)  # config_id -> remaining count
    
    # Game config
    max_players: int = 8
    planning_phase_duration: float = 30.0
    combat_max_duration: float = 45.0
    
    # History for replay
    state_history: List[Dict] = field(default_factory=list)
    
    # RNG Seed for determinism
    rng_seed: int = 0
    
    # --- State Queries ---
    
    @property
    def alive_players(self) -> List[PlayerState]:
        return [p for p in self.players.values() if p.is_alive]
    
    @property
    def alive_player_count(self) -> int:
        return len(self.alive_players)
    
    @property
    def is_game_over(self) -> bool:
        return self.alive_player_count <= 1
    
    def get_player(self, player_id: str) -> Optional[PlayerState]:
        return self.players.get(player_id)
    
    def get_unit(self, unit_id: str) -> Optional[UnitState]:
        return self.units.get(unit_id)
    
    def get_player_units(self, player_id: str, on_board_only: bool = False) -> List[UnitState]:
        """Get all units belonging to a player."""
        units = [u for u in self.units.values() if u.owner_id == player_id]
        if on_board_only:
            units = [u for u in units if u.is_on_board]
        return units
    
    # --- State Mutations (Server Authority) ---
    
    def add_player(self, player_id: str, display_name: str) -> bool:
        """Add a player to the game."""
        if len(self.players) >= self.max_players:
            return False
        if player_id in self.players:
            return False
        
        self.players[player_id] = PlayerState(
            player_id=player_id,
            display_name=display_name,
        )
        self.player_order.append(player_id)
        return True
    
    def remove_player(self, player_id: str):
        """Remove a player (disconnect/leave)."""
        if player_id in self.players:
            self.players[player_id].status = PlayerStatus.DISCONNECTED
    
    def create_unit(self, owner_id: str, config_id: str, **stats) -> Optional[UnitState]:
        """Create a new unit instance."""
        unit_id = str(uuid.uuid4())
        unit = UnitState(
            unit_id=unit_id,
            owner_id=owner_id,
            config_id=config_id,
            **stats
        )
        self.units[unit_id] = unit
        return unit
    
    def destroy_unit(self, unit_id: str):
        """Remove a unit from the game entirely."""
        unit = self.units.get(unit_id)
        if unit:
            # Remove from grid
            if unit.position:
                self.grid.remove_unit(unit_id)
            # Remove from player's lists
            player = self.players.get(unit.owner_id)
            if player:
                if unit_id in player.board_units:
                    player.board_units.remove(unit_id)
                if unit_id in player.bench_units:
                    player.bench_units.remove(unit_id)
            del self.units[unit_id]
    
    def transition_phase(self, new_phase: GamePhase):
        """Transition to a new game phase."""
        self.phase = new_phase
        if new_phase == GamePhase.PLANNING:
            self.phase_timer = self.planning_phase_duration
        elif new_phase == GamePhase.COMBAT:
            self.phase_timer = self.combat_max_duration
        elif new_phase == GamePhase.GAME_OVER:
            self._calculate_final_placements()
    
    def advance_round(self):
        """Move to next round."""
        self.current_round += 1
        # Stage progression: 1-1, 1-2, 1-3, 2-1, 2-2...
        if self.current_round % 3 == 0:
            self.current_stage += 1
    
    def _calculate_final_placements(self):
        """Assign final placement to remaining alive players."""
        alive = self.alive_players
        for player in alive:
            player.placement = 1  # Winner
    
    # --- Serialization ---
    
    def create_snapshot(self) -> Dict:
        """Create a full state snapshot for network transmission or history."""
        return {
            "game_id": self.game_id,
            "current_tick": self.current_tick,
            "current_round": self.current_round,
            "current_stage": self.current_stage,
            "phase": self.phase.value,
            "phase_timer": self.phase_timer,
            "players": {pid: p.serialize() for pid, p in self.players.items()},
            "units": {uid: u.serialize() for uid, u in self.units.items()},
            "grid": self.grid.serialize(),
            "combat_pairings": self.combat_pairings,
            "alive_count": self.alive_player_count,
            "rng_seed": self.rng_seed,
        }
    
    def create_player_view(self, player_id: str) -> Dict:
        """Create a state view tailored for a specific player (fog of war, etc.)."""
        snapshot = self.create_snapshot()
        # In auto-battlers, most info is public, but shop is private
        for pid, pdata in snapshot["players"].items():
            if pid != player_id:
                pdata.pop("shop_units", None)
        return snapshot
