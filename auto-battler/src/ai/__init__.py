"""
AI & Targeting Module
=====================
Unit AI state machine, A* pathfinding on hex grid, and target selection.
"""

from .pathfinding import AStarHex, PathResult
from .targeting import TargetingSystem, TargetPriority, ThreatEntry
from .unit_ai import UnitAI, AIState, AISystem

__all__ = [
    "AStarHex", "PathResult",
    "TargetingSystem", "TargetPriority", "ThreatEntry",
    "UnitAI", "AIState", "AISystem",
]
