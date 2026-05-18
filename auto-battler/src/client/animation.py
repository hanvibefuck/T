"""
Animation System
================
Manages all visual animations: unit movement, attacks, abilities, damage numbers.

Features:
- Tweening with easing functions
- Animation queues (sequential animations)
- Parallel animations
- Particle effects (basic)
- Damage number floaters
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Callable, Tuple, Any
from enum import Enum, auto
import math


# ============================================================
# EASING FUNCTIONS
# ============================================================

class EaseFunction(Enum):
    LINEAR = auto()
    EASE_IN = auto()
    EASE_OUT = auto()
    EASE_IN_OUT = auto()
    BOUNCE = auto()
    ELASTIC = auto()
    BACK = auto()


def ease(t: float, func: EaseFunction) -> float:
    """Apply easing function to normalized time t (0..1)."""
    t = max(0.0, min(1.0, t))
    
    if func == EaseFunction.LINEAR:
        return t
    elif func == EaseFunction.EASE_IN:
        return t * t
    elif func == EaseFunction.EASE_OUT:
        return 1.0 - (1.0 - t) * (1.0 - t)
    elif func == EaseFunction.EASE_IN_OUT:
        if t < 0.5:
            return 2 * t * t
        return 1 - pow(-2 * t + 2, 2) / 2
    elif func == EaseFunction.BOUNCE:
        if t < 1 / 2.75:
            return 7.5625 * t * t
        elif t < 2 / 2.75:
            t -= 1.5 / 2.75
            return 7.5625 * t * t + 0.75
        elif t < 2.5 / 2.75:
            t -= 2.25 / 2.75
            return 7.5625 * t * t + 0.9375
        else:
            t -= 2.625 / 2.75
            return 7.5625 * t * t + 0.984375
    elif func == EaseFunction.ELASTIC:
        if t == 0 or t == 1:
            return t
        return -pow(2, 10 * t - 10) * math.sin((t * 10 - 10.75) * (2 * math.pi / 3))
    elif func == EaseFunction.BACK:
        c1 = 1.70158
        c3 = c1 + 1
        return c3 * t * t * t - c1 * t * t
    
    return t


# ============================================================
# TWEEN
# ============================================================

@dataclass
class Tween:
    """A single interpolation between two values over time."""
    start_value: float
    end_value: float
    duration: float
    ease_func: EaseFunction = EaseFunction.EASE_OUT
    elapsed: float = 0.0
    is_complete: bool = False
    on_complete: Optional[Callable] = None
    
    @property
    def current_value(self) -> float:
        if self.duration <= 0:
            return self.end_value
        t = min(1.0, self.elapsed / self.duration)
        eased_t = ease(t, self.ease_func)
        return self.start_value + (self.end_value - self.start_value) * eased_t
    
    @property
    def progress(self) -> float:
        if self.duration <= 0:
            return 1.0
        return min(1.0, self.elapsed / self.duration)
    
    def update(self, delta_time: float):
        self.elapsed += delta_time
        if self.elapsed >= self.duration:
            self.is_complete = True
            if self.on_complete:
                self.on_complete()


# ============================================================
# ANIMATION TYPES
# ============================================================

class AnimationType(Enum):
    MOVE = auto()           # Unit moves to position
    ATTACK = auto()         # Attack lunge animation
    ABILITY_CAST = auto()   # Ability cast effect
    DAMAGE_NUMBER = auto()  # Floating damage text
    HEAL_NUMBER = auto()    # Floating heal text
    DEATH = auto()          # Unit death fade/shrink
    SPAWN = auto()          # Unit appear
    PROJECTILE = auto()     # Projectile from A to B
    SHAKE = auto()          # Screen/unit shake on hit
    STAR_UP = auto()        # Star upgrade effect
    BUFF_APPLY = auto()     # Buff/debuff visual
    PHASE_TRANSITION = auto()  # Phase change screen effect


@dataclass
class Animation:
    """A single animation instance."""
    anim_id: int
    anim_type: AnimationType
    target_id: str = ""  # Unit or UI element being animated
    
    # Position
    start_x: float = 0.0
    start_y: float = 0.0
    end_x: float = 0.0
    end_y: float = 0.0
    current_x: float = 0.0
    current_y: float = 0.0
    
    # Properties
    duration: float = 0.5
    elapsed: float = 0.0
    ease_func: EaseFunction = EaseFunction.EASE_OUT
    
    # Visual
    color: Tuple[int, int, int, int] = (255, 255, 255, 255)
    scale: float = 1.0
    alpha: float = 1.0
    rotation: float = 0.0
    text: str = ""
    sprite_id: str = ""
    
    # State
    is_playing: bool = True
    is_complete: bool = False
    loop: bool = False
    delay: float = 0.0  # Delay before starting
    
    # Callbacks
    on_complete: Optional[Callable] = None
    
    @property
    def progress(self) -> float:
        if self.duration <= 0:
            return 1.0
        return min(1.0, self.elapsed / self.duration)
    
    @property
    def eased_progress(self) -> float:
        return ease(self.progress, self.ease_func)

    def update(self, delta_time: float):
        """Update animation state."""
        if not self.is_playing:
            return
        
        # Handle delay
        if self.delay > 0:
            self.delay -= delta_time
            return
        
        self.elapsed += delta_time
        t = self.eased_progress
        
        # Interpolate position
        self.current_x = self.start_x + (self.end_x - self.start_x) * t
        self.current_y = self.start_y + (self.end_y - self.start_y) * t
        
        # Type-specific updates
        if self.anim_type == AnimationType.DAMAGE_NUMBER:
            # Float upward and fade
            self.current_y = self.start_y - 40 * t
            self.alpha = 1.0 - t * 0.7
            self.scale = 1.0 + t * 0.3
        
        elif self.anim_type == AnimationType.HEAL_NUMBER:
            self.current_y = self.start_y - 30 * t
            self.alpha = 1.0 - t * 0.5
            self.color = (50, 255, 50, int(255 * self.alpha))
        
        elif self.anim_type == AnimationType.DEATH:
            self.alpha = 1.0 - t
            self.scale = 1.0 - t * 0.5
        
        elif self.anim_type == AnimationType.SPAWN:
            self.alpha = t
            self.scale = 0.5 + t * 0.5
        
        elif self.anim_type == AnimationType.ATTACK:
            # Lunge forward and back
            if t < 0.5:
                # Forward
                lunge_t = t * 2
                self.current_x = self.start_x + (self.end_x - self.start_x) * 0.3 * ease(lunge_t, EaseFunction.EASE_OUT)
                self.current_y = self.start_y + (self.end_y - self.start_y) * 0.3 * ease(lunge_t, EaseFunction.EASE_OUT)
            else:
                # Back
                back_t = (t - 0.5) * 2
                offset_x = (self.end_x - self.start_x) * 0.3
                offset_y = (self.end_y - self.start_y) * 0.3
                self.current_x = self.start_x + offset_x * (1.0 - ease(back_t, EaseFunction.EASE_IN))
                self.current_y = self.start_y + offset_y * (1.0 - ease(back_t, EaseFunction.EASE_IN))
        
        elif self.anim_type == AnimationType.SHAKE:
            # Random-ish shake that decays
            intensity = (1.0 - t) * 5.0
            phase = self.elapsed * 30.0
            self.current_x = self.start_x + math.sin(phase) * intensity
            self.current_y = self.start_y + math.cos(phase * 1.3) * intensity
        
        elif self.anim_type == AnimationType.PROJECTILE:
            # Arc trajectory
            arc_height = 20.0
            arc_y = -4 * arc_height * t * (t - 1.0)  # Parabola
            self.current_y -= arc_y
        
        # Check completion
        if self.elapsed >= self.duration:
            if self.loop:
                self.elapsed = 0.0
            else:
                self.is_complete = True
                self.is_playing = False
                if self.on_complete:
                    self.on_complete()


# ============================================================
# ANIMATION SYSTEM
# ============================================================

class AnimationSystem:
    """
    Manages all active animations.
    
    Usage:
        anim_sys = AnimationSystem()
        anim_sys.play_move("unit_1", from_x, from_y, to_x, to_y)
        anim_sys.play_damage_number(x, y, "150", is_crit=True)
        
        # Each frame:
        anim_sys.update(delta_time)
        active = anim_sys.get_active_animations()
        # Render based on active animations
    """

    def __init__(self):
        self._animations: List[Animation] = []
        self._id_counter: int = 0
        self._unit_animations: Dict[str, List[int]] = {}  # unit_id -> anim_ids

    def _next_id(self) -> int:
        self._id_counter += 1
        return self._id_counter

    def update(self, delta_time: float):
        """Update all active animations."""
        for anim in self._animations:
            anim.update(delta_time)
        
        # Remove completed animations
        completed = [a for a in self._animations if a.is_complete]
        self._animations = [a for a in self._animations if not a.is_complete]
        
        # Clean up unit tracking
        for anim in completed:
            if anim.target_id in self._unit_animations:
                if anim.anim_id in self._unit_animations[anim.target_id]:
                    self._unit_animations[anim.target_id].remove(anim.anim_id)

    def get_active_animations(self) -> List[Animation]:
        """Get all currently active animations."""
        return self._animations.copy()

    def get_unit_offset(self, unit_id: str) -> Tuple[float, float]:
        """Get current animation offset for a unit (for rendering)."""
        anims = self._unit_animations.get(unit_id, [])
        offset_x = 0.0
        offset_y = 0.0
        for anim_id in anims:
            for anim in self._animations:
                if anim.anim_id == anim_id and anim.is_playing:
                    offset_x += anim.current_x - anim.start_x
                    offset_y += anim.current_y - anim.start_y
        return offset_x, offset_y

    def is_unit_animating(self, unit_id: str) -> bool:
        """Check if a unit has any active animations."""
        return bool(self._unit_animations.get(unit_id, []))

    # --- Animation Factories ---

    def play_move(self, unit_id: str, from_x: float, from_y: float,
                  to_x: float, to_y: float, duration: float = 0.3) -> int:
        """Play unit movement animation."""
        anim = Animation(
            anim_id=self._next_id(),
            anim_type=AnimationType.MOVE,
            target_id=unit_id,
            start_x=from_x, start_y=from_y,
            end_x=to_x, end_y=to_y,
            current_x=from_x, current_y=from_y,
            duration=duration,
            ease_func=EaseFunction.EASE_IN_OUT,
        )
        self._add_animation(anim)
        return anim.anim_id

    def play_attack(self, unit_id: str, unit_x: float, unit_y: float,
                    target_x: float, target_y: float) -> int:
        """Play attack lunge animation."""
        anim = Animation(
            anim_id=self._next_id(),
            anim_type=AnimationType.ATTACK,
            target_id=unit_id,
            start_x=unit_x, start_y=unit_y,
            end_x=target_x, end_y=target_y,
            current_x=unit_x, current_y=unit_y,
            duration=0.4,
            ease_func=EaseFunction.LINEAR,
        )
        self._add_animation(anim)
        return anim.anim_id

    def play_damage_number(self, x: float, y: float, amount: int,
                           is_crit: bool = False, is_magic: bool = False) -> int:
        """Play floating damage number."""
        color = (255, 255, 50, 255) if is_crit else (255, 100, 100, 255) if not is_magic else (150, 100, 255, 255)
        anim = Animation(
            anim_id=self._next_id(),
            anim_type=AnimationType.DAMAGE_NUMBER,
            start_x=x, start_y=y,
            current_x=x, current_y=y,
            end_x=x, end_y=y - 40,
            duration=1.2,
            text=f"{amount}" + ("!" if is_crit else ""),
            color=color,
            scale=1.5 if is_crit else 1.0,
        )
        self._add_animation(anim)
        return anim.anim_id

    def play_heal_number(self, x: float, y: float, amount: int) -> int:
        """Play floating heal number."""
        anim = Animation(
            anim_id=self._next_id(),
            anim_type=AnimationType.HEAL_NUMBER,
            start_x=x, start_y=y,
            current_x=x, current_y=y,
            end_x=x, end_y=y - 30,
            duration=1.0,
            text=f"+{amount}",
            color=(50, 255, 50, 255),
        )
        self._add_animation(anim)
        return anim.anim_id

    def play_death(self, unit_id: str, x: float, y: float) -> int:
        """Play death animation."""
        anim = Animation(
            anim_id=self._next_id(),
            anim_type=AnimationType.DEATH,
            target_id=unit_id,
            start_x=x, start_y=y,
            current_x=x, current_y=y,
            end_x=x, end_y=y,
            duration=0.8,
            ease_func=EaseFunction.EASE_IN,
        )
        self._add_animation(anim)
        return anim.anim_id

    def play_spawn(self, unit_id: str, x: float, y: float) -> int:
        """Play spawn/appear animation."""
        anim = Animation(
            anim_id=self._next_id(),
            anim_type=AnimationType.SPAWN,
            target_id=unit_id,
            start_x=x, start_y=y,
            current_x=x, current_y=y,
            end_x=x, end_y=y,
            duration=0.5,
            ease_func=EaseFunction.ELASTIC,
        )
        self._add_animation(anim)
        return anim.anim_id

    def play_projectile(self, from_x: float, from_y: float,
                        to_x: float, to_y: float,
                        sprite_id: str = "projectile_default",
                        duration: float = 0.4) -> int:
        """Play projectile animation."""
        anim = Animation(
            anim_id=self._next_id(),
            anim_type=AnimationType.PROJECTILE,
            start_x=from_x, start_y=from_y,
            end_x=to_x, end_y=to_y,
            current_x=from_x, current_y=from_y,
            duration=duration,
            sprite_id=sprite_id,
            ease_func=EaseFunction.LINEAR,
        )
        self._add_animation(anim)
        return anim.anim_id

    def play_shake(self, unit_id: str, x: float, y: float, 
                   intensity: float = 1.0) -> int:
        """Play shake animation (on hit)."""
        anim = Animation(
            anim_id=self._next_id(),
            anim_type=AnimationType.SHAKE,
            target_id=unit_id,
            start_x=x, start_y=y,
            current_x=x, current_y=y,
            end_x=x, end_y=y,
            duration=0.3,
            scale=intensity,
        )
        self._add_animation(anim)
        return anim.anim_id

    def clear_all(self):
        """Clear all animations."""
        self._animations.clear()
        self._unit_animations.clear()

    def _add_animation(self, anim: Animation):
        """Add animation to the system."""
        self._animations.append(anim)
        if anim.target_id:
            if anim.target_id not in self._unit_animations:
                self._unit_animations[anim.target_id] = []
            self._unit_animations[anim.target_id].append(anim.anim_id)
