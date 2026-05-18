"""
Combat System Orchestrator
===========================
Manages a full combat round between two players' units.
Integrates damage calculation, abilities, and status effects.

Deterministic: given same initial state + same RNG seed = same outcome.

Flow per tick:
1. Update status effects (tick DoTs, expire buffs)
2. Update ability cooldowns/cast times
3. For each alive unit (ordered by position for determinism):
   a. Check if stunned/disabled -> skip
   b. Check if should cast ability (full mana)
   c. Otherwise, process auto-attack
4. Collect events and check win condition
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Set
from enum import Enum, auto
import logging

from ..core.grid.hex_grid import HexGrid, OffsetCoord, offset_distance
from ..core.state.game_state import UnitState, GameState, GamePhase
from ..core.loop.game_loop import GameEvent, EventType
from .damage import DamageCalculator, DamageInstance, DamageType, DamageSource, AttackTimer
from .status_effects import StatusEffectSystem, StatusEffectType, EffectTickResult
from .abilities import AbilitySystem, Ability, AbilityEffect, AbilityEffectType, CastResult

logger = logging.getLogger(__name__)


class CombatState(Enum):
    """State of a combat instance."""
    PREPARING = auto()
    IN_PROGRESS = auto()
    RESOLVED = auto()


@dataclass
class CombatUnitRuntime:
    """Runtime combat data for a unit (reset each combat)."""
    unit_id: str
    attack_timer: AttackTimer = field(default_factory=AttackTimer)
    mana_per_attack: int = 10  # Mana gained on attack
    mana_per_hit: int = 10     # Mana gained when hit
    is_casting: bool = False
    
    # Stats snapshot (can be modified by buffs/debuffs during combat)
    base_ad: int = 0
    base_ap: int = 0
    base_armor: int = 0
    base_mr: int = 0


class CombatInstance:
    """
    A single combat instance between two sets of units.
    
    Each combat is isolated - has its own grid, effect tracking, etc.
    Multiple combats can run in parallel (one per player matchup).
    """

    def __init__(self, 
                 team_a_units: List[UnitState],
                 team_b_units: List[UnitState],
                 grid: HexGrid,
                 rng_seed: int = 0):
        
        self.state = CombatState.PREPARING
        self.grid = grid
        self.rng_seed = rng_seed
        self._rng_counter = 0
        
        # Teams
        self.team_a: Dict[str, UnitState] = {u.unit_id: u for u in team_a_units}
        self.team_b: Dict[str, UnitState] = {u.unit_id: u for u in team_b_units}
        self.all_units: Dict[str, UnitState] = {**self.team_a, **self.team_b}
        
        # Runtime data
        self._runtime: Dict[str, CombatUnitRuntime] = {}
        
        # Subsystems
        self.damage_calc = DamageCalculator()
        self.status_effects = StatusEffectSystem()
        self.ability_system = AbilitySystem()
        
        # Combat tracking
        self.tick_count: int = 0
        self.max_ticks: int = 900  # 45 seconds at 20Hz
        self.events: List[GameEvent] = []
        
        # Winner
        self.winner_team: Optional[str] = None  # "a" or "b" or None (draw)
        
        # Initialize runtime
        self._initialize()

    def _initialize(self):
        """Set up combat runtime for all units."""
        for unit_id, unit in self.all_units.items():
            runtime = CombatUnitRuntime(
                unit_id=unit_id,
                mana_per_attack=10,
                mana_per_hit=10,
                base_ad=unit.attack_damage,
                base_ap=unit.ability_power,
                base_armor=unit.armor,
                base_mr=unit.magic_resist,
            )
            runtime.attack_timer = AttackTimer(base_attack_speed=unit.attack_speed)
            self._runtime[unit_id] = runtime
        
        self.state = CombatState.IN_PROGRESS

    def _next_rng(self) -> int:
        """Deterministic pseudo-random number generator."""
        self._rng_counter += 1
        # Simple LCG for determinism
        seed = (self.rng_seed + self._rng_counter) * 6364136223846793005 + 1442695040888963407
        return seed & 0x7FFFFFFF

    def _rng_float(self) -> float:
        """Get a deterministic float between 0.0 and 1.0."""
        return (self._next_rng() % 10000) / 10000.0

    # --- Main Combat Tick ---

    def tick(self, delta_time: float) -> List[GameEvent]:
        """
        Execute one combat tick.
        Returns events generated this tick.
        """
        if self.state != CombatState.IN_PROGRESS:
            return []

        self.tick_count += 1
        self.events.clear()

        # 1. Update status effects
        tick_results = self.status_effects.update(delta_time)
        self._process_effect_ticks(tick_results)

        # 2. Update ability system
        finished_casting = self.ability_system.update(delta_time)
        for unit_id in finished_casting:
            if unit_id in self._runtime:
                self._runtime[unit_id].is_casting = False

        # 3. Process each alive unit (deterministic order: by position)
        alive_units = self._get_alive_ordered()
        
        for unit in alive_units:
            if not unit.is_alive:
                continue
            
            unit_id = unit.unit_id
            runtime = self._runtime.get(unit_id)
            if not runtime:
                continue

            # Skip if disabled
            if not self.status_effects.can_act(unit_id):
                continue
            
            # Skip if casting
            if runtime.is_casting:
                continue

            # Check ability cast (full mana)
            if (self.status_effects.can_cast(unit_id) and
                self.ability_system.can_cast(unit_id, unit.current_mana, unit.max_mana)):
                self._execute_ability(unit)
                continue

            # Auto-attack
            if self.status_effects.can_attack(unit_id):
                if runtime.attack_timer.update(delta_time):
                    self._execute_auto_attack(unit)

        # 4. Check win condition
        self._check_win_condition()

        # 5. Timeout check
        if self.tick_count >= self.max_ticks:
            self._resolve_timeout()

        return self.events.copy()

    # --- Auto Attack ---

    def _execute_auto_attack(self, attacker: UnitState):
        """Process an auto-attack from attacker to their current target."""
        target_id = attacker.current_target_id
        if not target_id or target_id not in self.all_units:
            return
        
        target = self.all_units[target_id]
        if not target.is_alive:
            return

        # Check range
        if attacker.position and target.position:
            dist = offset_distance(attacker.position, target.position)
            if dist > attacker.attack_range:
                return  # Out of range, AI should handle movement

        # Calculate damage
        is_crit = self._rng_float() < attacker.crit_chance
        
        # Get effective stats with status modifiers
        bonus_ad = 0  # Could come from buffs
        raw_damage = attacker.attack_damage + bonus_ad
        
        target_armor = target.armor + self.status_effects.get_armor_modifier(target_id)
        target_armor = max(0, target_armor)
        
        damage_instance = DamageInstance(
            source_unit_id=attacker.unit_id,
            target_unit_id=target_id,
            raw_amount=raw_damage,
            damage_type=DamageType.PHYSICAL,
            damage_source=DamageSource.AUTO_ATTACK,
            is_critical=is_crit,
            crit_multiplier=attacker.crit_damage,
        )

        # Process through shield first
        shield_remaining = self.status_effects.get_shield_amount(target_id)
        
        result = self.damage_calc.process_damage(
            damage_instance, target_armor, target.magic_resist, target.current_hp
        )
        
        actual_damage = result.actual_damage
        
        # Shield absorption
        if shield_remaining > 0:
            actual_damage = self.status_effects.consume_shield(target_id, actual_damage)

        # Apply damage
        if actual_damage > 0 and not self.status_effects.is_invulnerable(target_id):
            target.current_hp = max(0, target.current_hp - actual_damage)
            attacker.total_damage_dealt += actual_damage
            target.total_damage_taken += actual_damage

            # Mana gain
            runtime = self._runtime[attacker.unit_id]
            attacker.gain_mana(runtime.mana_per_attack)
            
            target_runtime = self._runtime.get(target_id)
            if target_runtime:
                target.gain_mana(target_runtime.mana_per_hit)

            # Emit event
            self.events.append(GameEvent(
                event_type=EventType.UNIT_ATTACKED,
                tick=self.tick_count,
                payload={
                    "attacker": attacker.unit_id,
                    "target": target_id,
                    "damage": actual_damage,
                    "is_crit": is_crit,
                    "target_hp": target.current_hp,
                }
            ))

            # Check kill
            if target.current_hp <= 0:
                self._unit_died(target, attacker)

    # --- Ability Execution ---

    def _execute_ability(self, caster: UnitState):
        """Execute a unit's ability."""
        ability = self.ability_system.get_unit_ability(caster.unit_id)
        if not ability:
            return

        # Start cast
        cast_time = self.ability_system.start_cast(caster.unit_id)
        if cast_time and cast_time > 0:
            self._runtime[caster.unit_id].is_casting = True
            # Ability will resolve when cast finishes
            # For simplicity, resolve instantly if cast_time == 0
            return

        # Resolve targets
        targets = self.ability_system.resolve_targets(
            ability, caster.unit_id, caster.position,
            {uid: u for uid, u in self.all_units.items() if u.is_alive},
            self.grid, self._next_rng()
        )

        if not targets:
            return

        # Reset mana
        caster.current_mana = 0

        # Apply each effect
        cast_result = CastResult(
            success=True,
            caster_id=caster.unit_id,
            ability_id=ability.ability_id,
            targets_hit=targets,
        )

        for effect in ability.effects:
            self._apply_ability_effect(caster, effect, targets)

        # Emit event
        self.events.append(GameEvent(
            event_type=EventType.UNIT_CAST_ABILITY,
            tick=self.tick_count,
            payload={
                "caster": caster.unit_id,
                "ability": ability.ability_id,
                "targets": targets,
            }
        ))

    def _apply_ability_effect(self, caster: UnitState, effect: AbilityEffect, targets: List[str]):
        """Apply a single ability effect to targets."""
        value = effect.calculate_value(
            caster.attack_damage, caster.ability_power,
            caster.max_hp, caster.star_level
        )

        for target_id in targets:
            target = self.all_units.get(target_id)
            if not target or not target.is_alive:
                continue

            if effect.effect_type == AbilityEffectType.DAMAGE:
                # Magic damage from abilities
                target_mr = target.magic_resist + self.status_effects.get_mr_modifier(target_id)
                dmg_instance = DamageInstance(
                    source_unit_id=caster.unit_id,
                    target_unit_id=target_id,
                    raw_amount=value,
                    damage_type=DamageType.MAGICAL,
                    damage_source=DamageSource.ABILITY,
                )
                result = self.damage_calc.process_damage(
                    dmg_instance, 0, max(0, target_mr), target.current_hp
                )
                
                actual = result.actual_damage
                # Shield check
                shield = self.status_effects.get_shield_amount(target_id)
                if shield > 0:
                    actual = self.status_effects.consume_shield(target_id, actual)
                
                if actual > 0 and not self.status_effects.is_invulnerable(target_id):
                    target.current_hp = max(0, target.current_hp - actual)
                    caster.total_damage_dealt += actual
                    target.total_damage_taken += actual
                    
                    self.events.append(GameEvent(
                        event_type=EventType.UNIT_TOOK_DAMAGE,
                        tick=self.tick_count,
                        payload={"target": target_id, "damage": actual, "type": "magical", "source": caster.unit_id}
                    ))
                    
                    if target.current_hp <= 0:
                        self._unit_died(target, caster)

            elif effect.effect_type == AbilityEffectType.HEAL:
                heal_reduction = self.status_effects.get_healing_reduction(target_id)
                actual_heal = int(value * (1.0 - heal_reduction))
                target.heal(actual_heal)
                
                self.events.append(GameEvent(
                    event_type=EventType.UNIT_HEALED,
                    tick=self.tick_count,
                    payload={"target": target_id, "amount": actual_heal, "source": caster.unit_id}
                ))

            elif effect.effect_type == AbilityEffectType.SHIELD:
                self.status_effects.apply_effect(
                    StatusEffectType.SHIELD, caster.unit_id, target_id,
                    duration=effect.duration, value=float(value), is_debuff=False, name="Shield"
                )

            elif effect.effect_type == AbilityEffectType.STUN:
                self.status_effects.apply_effect(
                    StatusEffectType.STUN, caster.unit_id, target_id,
                    duration=effect.duration, name="Stun"
                )

            elif effect.effect_type == AbilityEffectType.SILENCE:
                self.status_effects.apply_effect(
                    StatusEffectType.SILENCE, caster.unit_id, target_id,
                    duration=effect.duration, name="Silence"
                )

            elif effect.effect_type == AbilityEffectType.ROOT:
                self.status_effects.apply_effect(
                    StatusEffectType.ROOT, caster.unit_id, target_id,
                    duration=effect.duration, name="Root"
                )

            elif effect.effect_type == AbilityEffectType.KNOCKUP:
                self.status_effects.apply_effect(
                    StatusEffectType.KNOCKUP, caster.unit_id, target_id,
                    duration=effect.duration, name="Knockup"
                )

            elif effect.effect_type == AbilityEffectType.SLOW:
                self.status_effects.apply_effect(
                    StatusEffectType.SLOW, caster.unit_id, target_id,
                    duration=effect.duration, value=effect.value, name="Slow"
                )

            elif effect.effect_type == AbilityEffectType.BUFF_ATTACK_SPEED:
                self.status_effects.apply_effect(
                    StatusEffectType.ATTACK_SPEED_BUFF, caster.unit_id, target_id,
                    duration=effect.duration, value=float(value) / 100.0,
                    is_debuff=False, name="AS Buff"
                )

            elif effect.effect_type == AbilityEffectType.BURN_DOT:
                self.status_effects.apply_effect(
                    StatusEffectType.BURN, caster.unit_id, target_id,
                    duration=effect.duration, value=float(value),
                    tick_interval=effect.tick_interval, name="Burn"
                )

            elif effect.effect_type == AbilityEffectType.MANA_RESTORE:
                target.gain_mana(value)

    # --- Effect Tick Processing ---

    def _process_effect_ticks(self, tick_results: List[EffectTickResult]):
        """Process periodic effect tick results (DoTs, HoTs)."""
        for result in tick_results:
            target = self.all_units.get(result.target_unit_id)
            if not target or not target.is_alive:
                continue

            if result.damage > 0:
                if not self.status_effects.is_invulnerable(target.unit_id):
                    target.current_hp = max(0, target.current_hp - result.damage)
                    target.total_damage_taken += result.damage
                    
                    self.events.append(GameEvent(
                        event_type=EventType.UNIT_TOOK_DAMAGE,
                        tick=self.tick_count,
                        payload={"target": target.unit_id, "damage": result.damage, "type": "dot"}
                    ))
                    
                    if target.current_hp <= 0:
                        self._unit_died(target, None)

            if result.healing > 0:
                heal_reduction = self.status_effects.get_healing_reduction(target.unit_id)
                actual = int(result.healing * (1.0 - heal_reduction))
                target.heal(actual)

            if result.mana_change != 0:
                target.current_mana = max(0, target.current_mana + result.mana_change)

    # --- Unit Death ---

    def _unit_died(self, unit: UnitState, killer: Optional[UnitState]):
        """Handle unit death."""
        unit.is_alive = False
        unit.current_hp = 0
        
        if killer:
            killer.kills += 1
        
        # Clean up
        self.status_effects.clear_unit(unit.unit_id)
        self.ability_system.clear_unit(unit.unit_id)
        
        # Remove from grid
        if unit.position:
            self.grid.remove_unit(unit.unit_id)
        
        self.events.append(GameEvent(
            event_type=EventType.UNIT_DIED,
            tick=self.tick_count,
            payload={
                "unit_id": unit.unit_id,
                "killer": killer.unit_id if killer else None,
            }
        ))

    # --- Win Condition ---

    def _get_alive_ordered(self) -> List[UnitState]:
        """Get alive units in deterministic order (by position: col then row)."""
        alive = [u for u in self.all_units.values() if u.is_alive]
        alive.sort(key=lambda u: (u.position.col if u.position else 0, u.position.row if u.position else 0))
        return alive

    def _check_win_condition(self):
        """Check if one team has no alive units."""
        team_a_alive = any(u.is_alive for u in self.team_a.values())
        team_b_alive = any(u.is_alive for u in self.team_b.values())

        if not team_a_alive and not team_b_alive:
            # Draw
            self.state = CombatState.RESOLVED
            self.winner_team = None
        elif not team_a_alive:
            self.state = CombatState.RESOLVED
            self.winner_team = "b"
        elif not team_b_alive:
            self.state = CombatState.RESOLVED
            self.winner_team = "a"

    def _resolve_timeout(self):
        """Resolve combat on timeout (most remaining HP % wins)."""
        team_a_hp_pct = sum(
            u.current_hp / max(1, u.max_hp) for u in self.team_a.values() if u.is_alive
        )
        team_b_hp_pct = sum(
            u.current_hp / max(1, u.max_hp) for u in self.team_b.values() if u.is_alive
        )

        self.state = CombatState.RESOLVED
        if team_a_hp_pct > team_b_hp_pct:
            self.winner_team = "a"
        elif team_b_hp_pct > team_a_hp_pct:
            self.winner_team = "b"
        else:
            self.winner_team = None  # Draw

    # --- Query ---

    @property
    def is_resolved(self) -> bool:
        return self.state == CombatState.RESOLVED

    def get_surviving_units(self) -> List[UnitState]:
        """Get surviving units after combat."""
        return [u for u in self.all_units.values() if u.is_alive]

    def calculate_player_damage(self) -> int:
        """
        Calculate damage to losing player.
        Formula: base_damage + sum(surviving_unit_star_levels)
        """
        if not self.winner_team:
            return 0
        
        winners = self.team_a if self.winner_team == "a" else self.team_b
        surviving = [u for u in winners.values() if u.is_alive]
        
        # Base damage scales with round/stage
        base_damage = 2
        unit_damage = sum(u.star_level for u in surviving)
        
        return base_damage + unit_damage


# ============================================================
# COMBAT SYSTEM (Top-level, integrates with GameLoop)
# ============================================================

class CombatSystem:
    """
    Top-level combat system that integrates with the game loop.
    Manages multiple concurrent combat instances (one per matchup).
    """

    def __init__(self):
        self._active_combats: Dict[str, CombatInstance] = {}  # combat_id -> instance
        self._player_combats: Dict[str, str] = {}  # player_id -> combat_id

    def create_combat(self, combat_id: str,
                      team_a_units: List[UnitState],
                      team_b_units: List[UnitState],
                      grid: HexGrid,
                      rng_seed: int = 0) -> CombatInstance:
        """Create a new combat instance."""
        instance = CombatInstance(team_a_units, team_b_units, grid, rng_seed)
        self._active_combats[combat_id] = instance
        return instance

    def update(self, game_state: GameState, delta_time: float) -> List[GameEvent]:
        """
        Update all active combats. Called by game loop during COMBAT phase.
        """
        if game_state.phase != GamePhase.COMBAT:
            return []

        all_events = []
        resolved_combats = []

        for combat_id, combat in self._active_combats.items():
            events = combat.tick(delta_time)
            all_events.extend(events)
            
            if combat.is_resolved:
                resolved_combats.append(combat_id)

        # Clean up resolved combats
        for combat_id in resolved_combats:
            combat = self._active_combats.pop(combat_id)
            all_events.append(GameEvent(
                event_type=EventType.COMBAT_END,
                tick=game_state.current_tick,
                payload={
                    "combat_id": combat_id,
                    "winner_team": combat.winner_team,
                    "player_damage": combat.calculate_player_damage(),
                    "ticks": combat.tick_count,
                }
            ))

        return all_events

    @property
    def all_resolved(self) -> bool:
        """Check if all combats are resolved."""
        return len(self._active_combats) == 0
