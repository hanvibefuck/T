"""
Game Loop - Tick-Based Simulation
=================================
Authoritative server game loop running at 20-30Hz.
Processes inputs, updates state, and emits events deterministically.

Architecture:
  Input Queue -> Process Inputs -> Update Systems -> Emit Events -> Sleep

The loop is fixed-timestep to ensure determinism across different hardware.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
from enum import Enum, auto
import time
import logging

from ..state.game_state import GameState, GamePhase

logger = logging.getLogger(__name__)


# ============================================================
# INPUT COMMANDS (from clients)
# ============================================================

class CommandType(Enum):
    """All possible client commands."""
    PLACE_UNIT = auto()
    MOVE_UNIT = auto()
    SELL_UNIT = auto()
    BUY_UNIT = auto()
    BUY_XP = auto()
    REFRESH_SHOP = auto()
    LOCK_SHOP = auto()
    EQUIP_ITEM = auto()
    SWAP_UNITS = auto()
    TOGGLE_READY = auto()


@dataclass
class GameCommand:
    """A validated command from a client."""
    command_type: CommandType
    player_id: str
    tick: int  # The tick this command was issued
    payload: Dict = field(default_factory=dict)
    timestamp: float = 0.0


# ============================================================
# EVENTS (server -> clients)
# ============================================================

class EventType(Enum):
    """Server-emitted events."""
    GAME_STARTED = auto()
    PHASE_CHANGED = auto()
    ROUND_STARTED = auto()
    UNIT_PLACED = auto()
    UNIT_MOVED = auto()
    UNIT_SOLD = auto()
    UNIT_BOUGHT = auto()
    UNIT_ATTACKED = auto()
    UNIT_CAST_ABILITY = auto()
    UNIT_TOOK_DAMAGE = auto()
    UNIT_DIED = auto()
    UNIT_HEALED = auto()
    PLAYER_DAMAGED = auto()
    PLAYER_ELIMINATED = auto()
    GOLD_CHANGED = auto()
    LEVEL_UP = auto()
    SHOP_REFRESHED = auto()
    COMBAT_START = auto()
    COMBAT_END = auto()
    GAME_OVER = auto()
    STATE_SNAPSHOT = auto()


@dataclass
class GameEvent:
    """An event emitted by the server."""
    event_type: EventType
    tick: int
    payload: Dict = field(default_factory=dict)
    target_players: Optional[List[str]] = None  # None = broadcast to all


# ============================================================
# GAME LOOP
# ============================================================

class GameLoop:
    """
    Fixed-timestep authoritative game loop.
    
    Runs at a configurable tick rate (default 20Hz = 50ms per tick).
    Processes all queued commands, updates all systems, emits events.
    
    Usage:
        loop = GameLoop(tick_rate=20)
        loop.register_system("combat", combat_system.update)
        loop.start()
    """

    def __init__(self, tick_rate: int = 20, game_state: Optional[GameState] = None):
        self.tick_rate = tick_rate
        self.tick_interval = 1.0 / tick_rate  # seconds per tick
        self.state = game_state or GameState(tick_rate=tick_rate)
        
        # Command queue (buffered inputs)
        self._command_queue: List[GameCommand] = []
        
        # Event queue (to be sent to clients)
        self._event_queue: List[GameEvent] = []
        
        # Registered systems (update functions called each tick)
        self._systems: List[Tuple[str, Callable]] = []
        
        # Phase-specific systems
        self._phase_systems: Dict[GamePhase, List[Tuple[str, Callable]]] = {
            phase: [] for phase in GamePhase
        }
        
        # Callbacks
        self._on_event_callbacks: List[Callable[[GameEvent], None]] = []
        
        # Loop control
        self._running = False
        self._paused = False
        
        # Performance metrics
        self._tick_times: List[float] = []
        self._max_tick_history = 100

    # --- System Registration ---

    def register_system(self, name: str, update_fn: Callable[[GameState, float], List[GameEvent]],
                        phase: Optional[GamePhase] = None):
        """
        Register an update system.
        
        Args:
            name: System identifier for debugging
            update_fn: Function(game_state, delta_time) -> List[GameEvent]
            phase: If set, only runs during this phase. None = always runs.
        """
        if phase:
            self._phase_systems[phase].append((name, update_fn))
        else:
            self._systems.append((name, update_fn))
        logger.info(f"Registered system: {name} (phase={phase})")

    def on_event(self, callback: Callable[[GameEvent], None]):
        """Register a callback for when events are emitted."""
        self._on_event_callbacks.append(callback)

    # --- Command Processing ---

    def queue_command(self, command: GameCommand):
        """Queue a command for processing on the next tick."""
        command.tick = self.state.current_tick
        self._command_queue.append(command)

    def _process_commands(self) -> List[GameEvent]:
        """Process all queued commands. Returns generated events."""
        events = []
        commands = self._command_queue.copy()
        self._command_queue.clear()

        for cmd in commands:
            result = self._execute_command(cmd)
            if result:
                events.extend(result)

        return events

    def _execute_command(self, cmd: GameCommand) -> List[GameEvent]:
        """Execute a single command. Validates and applies to state."""
        events = []
        player = self.state.get_player(cmd.player_id)
        
        if not player:
            logger.warning(f"Command from unknown player: {cmd.player_id}")
            return events

        # Only process placement commands during planning phase
        planning_commands = {
            CommandType.PLACE_UNIT, CommandType.MOVE_UNIT,
            CommandType.SELL_UNIT, CommandType.BUY_UNIT,
            CommandType.BUY_XP, CommandType.REFRESH_SHOP,
            CommandType.LOCK_SHOP, CommandType.EQUIP_ITEM,
            CommandType.SWAP_UNITS
        }
        
        if cmd.command_type in planning_commands and self.state.phase != GamePhase.PLANNING:
            logger.debug(f"Rejected command {cmd.command_type} - not in planning phase")
            return events

        # Dispatch command
        if cmd.command_type == CommandType.PLACE_UNIT:
            events.extend(self._cmd_place_unit(player, cmd.payload))
        elif cmd.command_type == CommandType.MOVE_UNIT:
            events.extend(self._cmd_move_unit(player, cmd.payload))
        elif cmd.command_type == CommandType.SELL_UNIT:
            events.extend(self._cmd_sell_unit(player, cmd.payload))
        elif cmd.command_type == CommandType.BUY_UNIT:
            events.extend(self._cmd_buy_unit(player, cmd.payload))
        elif cmd.command_type == CommandType.BUY_XP:
            events.extend(self._cmd_buy_xp(player, cmd.payload))
        elif cmd.command_type == CommandType.REFRESH_SHOP:
            events.extend(self._cmd_refresh_shop(player, cmd.payload))

        return events

    # --- Command Handlers ---

    def _cmd_place_unit(self, player, payload: Dict) -> List[GameEvent]:
        """Place a unit from bench to board."""
        unit_id = payload.get("unit_id")
        col = payload.get("col")
        row = payload.get("row")
        
        if not all([unit_id, col is not None, row is not None]):
            return []
        
        unit = self.state.get_unit(unit_id)
        if not unit or unit.owner_id != player.player_id:
            return []
        
        if not player.can_place_unit and not unit.is_on_board:
            return []

        from ..grid.hex_grid import OffsetCoord
        coord = OffsetCoord(col, row)
        
        if self.state.grid.place_unit(unit_id, coord):
            unit.position = coord
            unit.is_on_board = True
            if unit_id in player.bench_units:
                player.bench_units.remove(unit_id)
            if unit_id not in player.board_units:
                player.board_units.append(unit_id)
            
            return [GameEvent(
                event_type=EventType.UNIT_PLACED,
                tick=self.state.current_tick,
                payload={"unit_id": unit_id, "col": col, "row": row, "player_id": player.player_id}
            )]
        return []

    def _cmd_move_unit(self, player, payload: Dict) -> List[GameEvent]:
        """Move a unit to a different board position."""
        unit_id = payload.get("unit_id")
        col = payload.get("col")
        row = payload.get("row")
        
        if not all([unit_id, col is not None, row is not None]):
            return []
        
        unit = self.state.get_unit(unit_id)
        if not unit or unit.owner_id != player.player_id:
            return []

        from ..grid.hex_grid import OffsetCoord
        coord = OffsetCoord(col, row)
        
        if self.state.grid.move_unit(unit_id, coord):
            unit.position = coord
            return [GameEvent(
                event_type=EventType.UNIT_MOVED,
                tick=self.state.current_tick,
                payload={"unit_id": unit_id, "col": col, "row": row}
            )]
        return []

    def _cmd_sell_unit(self, player, payload: Dict) -> List[GameEvent]:
        """Sell a unit back to pool."""
        unit_id = payload.get("unit_id")
        unit = self.state.get_unit(unit_id)
        if not unit or unit.owner_id != player.player_id:
            return []
        
        # Return gold based on star level
        sell_value = unit.star_level  # Simplified: 1g per star
        player.add_gold(sell_value)
        
        # Return unit to pool
        pool_return = 1 if unit.star_level == 1 else (3 if unit.star_level == 2 else 9)
        if unit.config_id in self.state.unit_pool:
            self.state.unit_pool[unit.config_id] += pool_return
        
        self.state.destroy_unit(unit_id)
        
        return [
            GameEvent(
                event_type=EventType.UNIT_SOLD,
                tick=self.state.current_tick,
                payload={"unit_id": unit_id, "player_id": player.player_id}
            ),
            GameEvent(
                event_type=EventType.GOLD_CHANGED,
                tick=self.state.current_tick,
                payload={"player_id": player.player_id, "gold": player.gold},
                target_players=[player.player_id]
            )
        ]

    def _cmd_buy_unit(self, player, payload: Dict) -> List[GameEvent]:
        """Buy a unit from shop."""
        shop_index = payload.get("shop_index")
        if shop_index is None or shop_index >= len(player.shop_units):
            return []
        
        config_id = player.shop_units[shop_index]
        if not config_id:
            return []
        
        cost = payload.get("cost", 1)  # Would come from config
        if not player.spend_gold(cost):
            return []
        
        # Create unit on bench
        if len(player.bench_units) >= player.max_bench_size:
            player.add_gold(cost)  # Refund
            return []
        
        unit = self.state.create_unit(
            owner_id=player.player_id,
            config_id=config_id,
        )
        if unit:
            player.bench_units.append(unit.unit_id)
            player.shop_units[shop_index] = ""  # Clear shop slot
            
            # Remove from pool
            if config_id in self.state.unit_pool:
                self.state.unit_pool[config_id] = max(0, self.state.unit_pool[config_id] - 1)
            
            return [GameEvent(
                event_type=EventType.UNIT_BOUGHT,
                tick=self.state.current_tick,
                payload={"unit_id": unit.unit_id, "config_id": config_id, "player_id": player.player_id},
                target_players=[player.player_id]
            )]
        return []

    def _cmd_buy_xp(self, player, payload: Dict) -> List[GameEvent]:
        """Buy 4 XP for 4 gold."""
        xp_cost = 4
        xp_amount = 4
        
        if not player.spend_gold(xp_cost):
            return []
        
        player.xp += xp_amount
        events = []
        
        # Check level up
        while player.xp >= player.xp_to_next_level and player.level < 9:
            player.xp -= player.xp_to_next_level
            player.level += 1
            player.max_board_size = player.level
            # XP requirements scale: 2, 2, 6, 10, 20, 36, 56, 80
            xp_table = [0, 2, 2, 6, 10, 20, 36, 56, 80]
            if player.level < 9:
                player.xp_to_next_level = xp_table[player.level]
            events.append(GameEvent(
                event_type=EventType.LEVEL_UP,
                tick=self.state.current_tick,
                payload={"player_id": player.player_id, "level": player.level}
            ))
        
        return events

    def _cmd_refresh_shop(self, player, payload: Dict) -> List[GameEvent]:
        """Refresh shop for 2 gold."""
        if not player.spend_gold(2):
            return []
        
        # Shop refresh logic will be handled by economy system
        return [GameEvent(
            event_type=EventType.SHOP_REFRESHED,
            tick=self.state.current_tick,
            payload={"player_id": player.player_id},
            target_players=[player.player_id]
        )]

    # --- Main Loop ---

    def tick(self) -> List[GameEvent]:
        """
        Execute one simulation tick. This is the core loop iteration.
        
        Returns all events generated this tick.
        """
        tick_start = time.perf_counter()
        all_events = []
        
        # 1. Process queued commands
        cmd_events = self._process_commands()
        all_events.extend(cmd_events)
        
        # 2. Update phase timer
        self.state.phase_timer -= self.tick_interval
        if self.state.phase_timer <= 0:
            phase_events = self._handle_phase_timeout()
            all_events.extend(phase_events)
        
        # 3. Run global systems
        for name, system_fn in self._systems:
            try:
                events = system_fn(self.state, self.tick_interval)
                if events:
                    all_events.extend(events)
            except Exception as e:
                logger.error(f"System '{name}' error: {e}")
        
        # 4. Run phase-specific systems
        phase_systems = self._phase_systems.get(self.state.phase, [])
        for name, system_fn in phase_systems:
            try:
                events = system_fn(self.state, self.tick_interval)
                if events:
                    all_events.extend(events)
            except Exception as e:
                logger.error(f"Phase system '{name}' error: {e}")
        
        # 5. Advance tick counter
        self.state.current_tick += 1
        
        # 6. Emit events
        for event in all_events:
            for callback in self._on_event_callbacks:
                try:
                    callback(event)
                except Exception as e:
                    logger.error(f"Event callback error: {e}")
        
        # 7. Track performance
        tick_duration = time.perf_counter() - tick_start
        self._tick_times.append(tick_duration)
        if len(self._tick_times) > self._max_tick_history:
            self._tick_times.pop(0)
        
        if tick_duration > self.tick_interval:
            logger.warning(
                f"Tick {self.state.current_tick} took {tick_duration*1000:.1f}ms "
                f"(budget: {self.tick_interval*1000:.1f}ms)"
            )
        
        return all_events

    def _handle_phase_timeout(self) -> List[GameEvent]:
        """Handle automatic phase transitions when timer expires."""
        events = []
        
        if self.state.phase == GamePhase.PLANNING:
            # Transition to combat
            self.state.transition_phase(GamePhase.COMBAT)
            events.append(GameEvent(
                event_type=EventType.PHASE_CHANGED,
                tick=self.state.current_tick,
                payload={"phase": "combat"}
            ))
            events.append(GameEvent(
                event_type=EventType.COMBAT_START,
                tick=self.state.current_tick,
                payload={"round": self.state.current_round}
            ))
        
        elif self.state.phase == GamePhase.COMBAT:
            # Combat timed out - resolve
            self.state.transition_phase(GamePhase.POST_COMBAT)
            events.append(GameEvent(
                event_type=EventType.COMBAT_END,
                tick=self.state.current_tick,
                payload={"round": self.state.current_round, "timeout": True}
            ))
        
        elif self.state.phase == GamePhase.POST_COMBAT:
            # Check game over
            if self.state.is_game_over:
                self.state.transition_phase(GamePhase.GAME_OVER)
                events.append(GameEvent(
                    event_type=EventType.GAME_OVER,
                    tick=self.state.current_tick,
                    payload={"winner": self.state.alive_players[0].player_id if self.state.alive_players else None}
                ))
            else:
                # Next round
                self.state.advance_round()
                self.state.transition_phase(GamePhase.PLANNING)
                events.append(GameEvent(
                    event_type=EventType.PHASE_CHANGED,
                    tick=self.state.current_tick,
                    payload={"phase": "planning", "round": self.state.current_round}
                ))
                events.append(GameEvent(
                    event_type=EventType.ROUND_STARTED,
                    tick=self.state.current_tick,
                    payload={"round": self.state.current_round, "stage": self.state.current_stage}
                ))
        
        return events

    # --- Loop Control ---

    def run(self, max_ticks: Optional[int] = None):
        """
        Run the game loop synchronously.
        For production, this would run in an async event loop or dedicated thread.
        """
        self._running = True
        ticks_run = 0
        
        logger.info(f"Game loop started at {self.tick_rate}Hz (game_id={self.state.game_id})")
        
        while self._running:
            if max_ticks and ticks_run >= max_ticks:
                break
            
            if not self._paused:
                self.tick()
                ticks_run += 1
            
            # Sleep to maintain tick rate
            # In production, use async sleep or precise timing
            time.sleep(self.tick_interval)

    def stop(self):
        """Stop the game loop."""
        self._running = False
        logger.info("Game loop stopped")

    def pause(self):
        """Pause the game loop."""
        self._paused = True

    def resume(self):
        """Resume the game loop."""
        self._paused = False

    # --- Metrics ---

    @property
    def avg_tick_time_ms(self) -> float:
        if not self._tick_times:
            return 0.0
        return (sum(self._tick_times) / len(self._tick_times)) * 1000

    @property
    def max_tick_time_ms(self) -> float:
        if not self._tick_times:
            return 0.0
        return max(self._tick_times) * 1000

    @property
    def tick_budget_usage(self) -> float:
        """Percentage of tick budget used (>100% means lag)."""
        if not self._tick_times:
            return 0.0
        avg = sum(self._tick_times) / len(self._tick_times)
        return (avg / self.tick_interval) * 100
