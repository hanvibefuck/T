"""
Unit AI State Machine
======================
Controls individual unit behavior during combat.

State Machine:
  IDLE -> ACQUIRING_TARGET -> MOVING -> ATTACKING -> CASTING
  
  Any state -> DISABLED (stunned/banished)
  Any state -> DEAD

Each tick, the AI evaluates its current state and transitions as needed.
All decisions are deterministic.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Optional, Set
import logging

from ..core.grid.hex_grid import HexGrid, OffsetCoord, offset_distance
from ..core.state.game_state import UnitState, GameState, GamePhase
from ..core.loop.game_loop import GameEvent, EventType
from .pathfinding import AStarHex, PathResult
from .targeting import TargetingSystem, TargetingContext, TargetingBehavior

logger = logging.getLogger(__name__)


class AIState(Enum):
    """Unit AI states."""
    IDLE = auto()               # No target, waiting
    ACQUIRING_TARGET = auto()   # Looking for a target
    MOVING = auto()             # Moving toward target
    IN_RANGE = auto()           # In attack range, attacking
    CASTING = auto()            # Casting ability (locked)
    DISABLED = auto()           # Stunned/silenced/etc
    DEAD = auto()               # Unit is dead


@dataclass
class UnitAI:
    """
    AI controller for a single unit.
    Manages state transitions, movement, and action decisions.
    """
    unit_id: str
    state: AIState = AIState.IDLE
    behavior: TargetingBehavior = TargetingBehavior.DEFAULT
    
    # Movement
    current_path: List[OffsetCoord] = field(default_factory=list)
    path_index: int = 0
    move_cooldown: float = 0.0  # Time until next move step
    move_speed: float = 1.0     # Tiles per second
    
    # Targeting
    current_target_id: Optional[str] = None
    retarget_cooldown: float = 0.0
    retarget_interval: float = 0.5  # Re-evaluate target every 0.5s
    
    # State tracking
    time_in_state: float = 0.0
    stuck_counter: int = 0  # Detect stuck units
    
    @property
    def has_path(self) -> bool:
        return len(self.current_path) > 0 and self.path_index < len(self.current_path)
    
    @property 
    def next_waypoint(self) -> Optional[OffsetCoord]:
        if self.has_path and self.path_index + 1 < len(self.current_path):
            return self.current_path[self.path_index + 1]
        return None

    def clear_path(self):
        self.current_path.clear()
        self.path_index = 0

    def transition_to(self, new_state: AIState):
        """Transition to a new state."""
        if self.state != new_state:
            self.state = new_state
            self.time_in_state = 0.0


class AISystem:
    """
    Manages AI for all units in a combat instance.
    
    Each tick:
    1. Update disabled states (check if CC expired)
    2. For each active unit, run state machine
    3. Execute movement
    4. Update targeting
    """

    def __init__(self, grid: HexGrid):
        self.grid = grid
        self.pathfinder = AStarHex(grid)
        self.targeting = TargetingSystem()
        
        # Unit AI instances
        self._ais: Dict[str, UnitAI] = {}
        
        # Reference to units (set externally)
        self._units: Dict[str, UnitState] = {}
        
        # Track which team each unit belongs to
        self._team_a_ids: Set[str] = set()
        self._team_b_ids: Set[str] = set()

    def initialize(self, units: Dict[str, UnitState], 
                   team_a_ids: Set[str], team_b_ids: Set[str]):
        """Initialize AI for all units at combat start."""
        self._units = units
        self._team_a_ids = team_a_ids
        self._team_b_ids = team_b_ids
        
        for unit_id, unit in units.items():
            behavior = TargetingBehavior.DEFAULT  # Could be configured per unit
            ai = UnitAI(
                unit_id=unit_id,
                behavior=behavior,
                move_speed=unit.move_speed,
                state=AIState.ACQUIRING_TARGET,
            )
            self._ais[unit_id] = ai
            self.targeting.initialize_unit(unit_id, behavior)

    def update(self, delta_time: float, can_act_fn=None, can_move_fn=None) -> List[GameEvent]:
        """
        Update all unit AIs for one tick.
        
        Args:
            delta_time: Time step
            can_act_fn: Function(unit_id) -> bool (from status effect system)
            can_move_fn: Function(unit_id) -> bool (from status effect system)
            
        Returns:
            List of movement/targeting events
        """
        events = []
        
        for unit_id, ai in self._ais.items():
            unit = self._units.get(unit_id)
            if not unit or not unit.is_alive:
                ai.transition_to(AIState.DEAD)
                continue
            
            # Check if disabled
            if can_act_fn and not can_act_fn(unit_id):
                ai.transition_to(AIState.DISABLED)
                ai.time_in_state += delta_time
                continue
            
            # If was disabled, transition back
            if ai.state == AIState.DISABLED:
                ai.transition_to(AIState.ACQUIRING_TARGET)
            
            # Run state machine
            ai.time_in_state += delta_time
            new_events = self._run_state_machine(ai, unit, delta_time, can_move_fn)
            events.extend(new_events)
        
        return events

    def _run_state_machine(self, ai: UnitAI, unit: UnitState, delta_time: float,
                           can_move_fn) -> List[GameEvent]:
        """Execute one tick of the AI state machine for a unit."""
        events = []
        
        if ai.state == AIState.IDLE or ai.state == AIState.ACQUIRING_TARGET:
            # Find a target
            target = self._find_target(ai, unit)
            if target:
                ai.current_target_id = target
                unit.current_target_id = target
                
                # Check if already in range
                if self._is_in_range(unit, target):
                    ai.transition_to(AIState.IN_RANGE)
                else:
                    ai.transition_to(AIState.MOVING)
                    self._calculate_path(ai, unit)
            else:
                ai.transition_to(AIState.IDLE)
        
        elif ai.state == AIState.MOVING:
            # Check if target is still valid
            if not self._is_target_valid(ai.current_target_id):
                ai.transition_to(AIState.ACQUIRING_TARGET)
                ai.clear_path()
                return events
            
            # Check if now in range
            if self._is_in_range(unit, ai.current_target_id):
                ai.transition_to(AIState.IN_RANGE)
                ai.clear_path()
                return events
            
            # Move along path
            if can_move_fn and not can_move_fn(ai.unit_id):
                return events  # Rooted
            
            move_event = self._process_movement(ai, unit, delta_time)
            if move_event:
                events.append(move_event)
            
            # If path is exhausted, recalculate
            if not ai.has_path:
                if self._is_in_range(unit, ai.current_target_id):
                    ai.transition_to(AIState.IN_RANGE)
                else:
                    # Recalculate path
                    self._calculate_path(ai, unit)
                    ai.stuck_counter += 1
                    if ai.stuck_counter > 5:
                        # Give up on this target, retarget
                        ai.transition_to(AIState.ACQUIRING_TARGET)
                        ai.stuck_counter = 0
        
        elif ai.state == AIState.IN_RANGE:
            # Verify still in range
            if not self._is_target_valid(ai.current_target_id):
                ai.transition_to(AIState.ACQUIRING_TARGET)
                return events
            
            if not self._is_in_range(unit, ai.current_target_id):
                # Target moved out of range
                ai.transition_to(AIState.MOVING)
                self._calculate_path(ai, unit)
                return events
            
            # Periodically re-evaluate target (for assassins, etc.)
            ai.retarget_cooldown -= delta_time
            if ai.retarget_cooldown <= 0:
                ai.retarget_cooldown = ai.retarget_interval
                better_target = self._find_target(ai, unit)
                if better_target and better_target != ai.current_target_id:
                    # Only switch if behavior encourages it
                    if ai.behavior in {TargetingBehavior.ASSASSIN, TargetingBehavior.SNIPER}:
                        ai.current_target_id = better_target
                        unit.current_target_id = better_target
                        if not self._is_in_range(unit, better_target):
                            ai.transition_to(AIState.MOVING)
                            self._calculate_path(ai, unit)

        elif ai.state == AIState.CASTING:
            # Wait for cast to finish (handled by ability system)
            pass
        
        return events

    def _find_target(self, ai: UnitAI, unit: UnitState) -> Optional[str]:
        """Find best target using targeting system."""
        # Get enemies
        if unit.unit_id in self._team_a_ids:
            enemy_ids = self._team_b_ids
        else:
            enemy_ids = self._team_a_ids
        
        enemies = []
        enemy_positions = {}
        for eid in enemy_ids:
            enemy = self._units.get(eid)
            if enemy and enemy.is_alive and enemy.position:
                enemies.append(enemy)
                enemy_positions[eid] = enemy.position
        
        if not enemies:
            return None
        
        context = TargetingContext(
            unit=unit,
            unit_position=unit.position,
            enemies=enemies,
            enemy_positions=enemy_positions,
            attack_range=unit.attack_range,
            behavior=ai.behavior,
        )
        
        return self.targeting.select_target(context)

    def _is_target_valid(self, target_id: Optional[str]) -> bool:
        """Check if target is alive and in game."""
        if not target_id:
            return False
        target = self._units.get(target_id)
        return target is not None and target.is_alive

    def _is_in_range(self, unit: UnitState, target_id: str) -> bool:
        """Check if unit is within attack range of target."""
        target = self._units.get(target_id)
        if not target or not target.position or not unit.position:
            return False
        distance = offset_distance(unit.position, target.position)
        return distance <= unit.attack_range

    def _calculate_path(self, ai: UnitAI, unit: UnitState):
        """Calculate path to current target."""
        if not ai.current_target_id or not unit.position:
            ai.clear_path()
            return
        
        target = self._units.get(ai.current_target_id)
        if not target or not target.position:
            ai.clear_path()
            return
        
        # Invalidate cache (positions change)
        self.pathfinder.invalidate_cache()
        
        # Find path to attack range
        if unit.attack_range <= 1:
            # Melee: path to adjacent tile
            result = self.pathfinder.get_adjacent_to_target(
                unit.position, target.position,
                ignore_units={unit.unit_id}
            )
        else:
            # Ranged: path to within attack range
            result = self.pathfinder.find_path_to_range(
                unit.position, target.position,
                unit.attack_range,
                ignore_units={unit.unit_id}
            )
        
        if result.found and len(result.path) > 1:
            ai.current_path = result.path
            ai.path_index = 0
            ai.stuck_counter = 0
        else:
            ai.clear_path()

    def _process_movement(self, ai: UnitAI, unit: UnitState, delta_time: float) -> Optional[GameEvent]:
        """Process one movement step for a unit."""
        ai.move_cooldown -= delta_time
        
        if ai.move_cooldown > 0:
            return None
        
        # Get next waypoint
        next_wp = ai.next_waypoint
        if not next_wp:
            ai.clear_path()
            return None
        
        # Check if next tile is still walkable
        if not self.grid.is_walkable(next_wp):
            # Recalculate path
            ai.clear_path()
            return None
        
        # Move unit
        old_pos = unit.position
        if self.grid.move_unit(unit.unit_id, next_wp):
            unit.position = next_wp
            ai.path_index += 1
            ai.move_cooldown = 1.0 / ai.move_speed  # Time until next step
            
            return GameEvent(
                event_type=EventType.UNIT_MOVED,
                tick=0,  # Will be set by caller
                payload={
                    "unit_id": unit.unit_id,
                    "from_col": old_pos.col if old_pos else 0,
                    "from_row": old_pos.row if old_pos else 0,
                    "to_col": next_wp.col,
                    "to_row": next_wp.row,
                }
            )
        else:
            # Move failed (tile became occupied)
            ai.clear_path()
        
        return None

    def set_casting(self, unit_id: str):
        """Mark unit as casting (from ability system)."""
        ai = self._ais.get(unit_id)
        if ai:
            ai.transition_to(AIState.CASTING)

    def finish_casting(self, unit_id: str):
        """Mark unit as done casting."""
        ai = self._ais.get(unit_id)
        if ai:
            ai.transition_to(AIState.IN_RANGE)

    def unit_died(self, unit_id: str):
        """Handle unit death."""
        ai = self._ais.get(unit_id)
        if ai:
            ai.transition_to(AIState.DEAD)
        self.targeting.clear_unit(unit_id)

    def get_ai_state(self, unit_id: str) -> Optional[AIState]:
        """Get current AI state for a unit."""
        ai = self._ais.get(unit_id)
        return ai.state if ai else None

    def serialize(self) -> Dict:
        """Serialize AI state for debugging/replay."""
        return {
            uid: {
                "state": ai.state.name,
                "target": ai.current_target_id,
                "path_len": len(ai.current_path) - ai.path_index if ai.has_path else 0,
            }
            for uid, ai in self._ais.items()
        }
