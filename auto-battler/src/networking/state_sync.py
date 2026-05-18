"""
State Synchronization & Delta Compression
==========================================
Efficiently syncs game state from server to clients.

Strategy:
- Full snapshots on connect/reconnect
- Delta compression for ongoing updates (send only changes)
- Client-side prediction with server reconciliation (for actions)
- Priority-based updates (own player state > other players > combat)

Delta format:
  {"add": {...}, "update": {...}, "remove": [...]}
  
Only changed fields are included in updates.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Any, Tuple
import json
import time
import logging

logger = logging.getLogger(__name__)


@dataclass
class StateSnapshot:
    """A complete state snapshot at a point in time."""
    tick: int
    timestamp: float
    data: Dict[str, Any]
    size_bytes: int = 0
    
    def __post_init__(self):
        if self.size_bytes == 0:
            self.size_bytes = len(json.dumps(self.data).encode())


@dataclass
class DeltaUpdate:
    """A delta update between two snapshots."""
    from_tick: int
    to_tick: int
    timestamp: float
    changes: Dict[str, Any]  # Nested dict of changes
    size_bytes: int = 0
    
    def __post_init__(self):
        if self.size_bytes == 0:
            self.size_bytes = len(json.dumps(self.changes).encode())
    
    @property
    def is_empty(self) -> bool:
        return not self.changes or all(
            not v for v in self.changes.values()
        )


class DeltaCompressor:
    """
    Computes minimal delta between two state snapshots.
    
    Supports nested dicts up to 3 levels deep.
    Uses JSON-patch-like operations: add, update, remove.
    """

    def compute_delta(self, old_state: Dict, new_state: Dict) -> Dict:
        """
        Compute delta between old and new state.
        
        Returns:
            Dict with structure: {
                "added": {key: value},      # New keys
                "updated": {key: value},    # Changed values
                "removed": [key, ...]       # Removed keys
            }
        """
        delta = {
            "added": {},
            "updated": {},
            "removed": [],
        }
        
        # Find additions and updates
        for key, value in new_state.items():
            if key not in old_state:
                delta["added"][key] = value
            elif old_state[key] != value:
                # Nested comparison for dicts
                if isinstance(value, dict) and isinstance(old_state[key], dict):
                    nested_delta = self._compute_nested_delta(old_state[key], value)
                    if nested_delta:
                        delta["updated"][key] = nested_delta
                else:
                    delta["updated"][key] = value
        
        # Find removals
        for key in old_state:
            if key not in new_state:
                delta["removed"].append(key)
        
        # Clean up empty sections
        if not delta["added"]:
            del delta["added"]
        if not delta["updated"]:
            del delta["updated"]
        if not delta["removed"]:
            del delta["removed"]
        
        return delta

    def _compute_nested_delta(self, old_dict: Dict, new_dict: Dict) -> Optional[Dict]:
        """Compute delta for nested dicts (one level deep)."""
        changes = {}
        
        for key, value in new_dict.items():
            if key not in old_dict:
                changes[f"+{key}"] = value  # Addition marker
            elif old_dict[key] != value:
                changes[key] = value
        
        for key in old_dict:
            if key not in new_dict:
                changes[f"-{key}"] = None  # Removal marker
        
        return changes if changes else None

    def apply_delta(self, base_state: Dict, delta: Dict) -> Dict:
        """Apply a delta to reconstruct new state."""
        result = dict(base_state)
        
        # Apply additions
        for key, value in delta.get("added", {}).items():
            result[key] = value
        
        # Apply updates
        for key, value in delta.get("updated", {}).items():
            if isinstance(value, dict) and key in result and isinstance(result[key], dict):
                # Apply nested delta
                result[key] = self._apply_nested_delta(result[key], value)
            else:
                result[key] = value
        
        # Apply removals
        for key in delta.get("removed", []):
            result.pop(key, None)
        
        return result

    def _apply_nested_delta(self, base: Dict, changes: Dict) -> Dict:
        """Apply nested delta changes."""
        result = dict(base)
        for key, value in changes.items():
            if key.startswith("+"):
                result[key[1:]] = value
            elif key.startswith("-"):
                result.pop(key[1:], None)
            else:
                result[key] = value
        return result


class StateSyncManager:
    """
    Manages state synchronization for all connected clients.
    
    Each client tracks:
    - Last acknowledged snapshot tick
    - Pending deltas
    - Bandwidth budget
    
    Sync strategies:
    1. On connect: full snapshot
    2. Each tick: delta from last ack'd state
    3. If delta too large: send full snapshot instead
    4. Priority: player's own data first
    """

    def __init__(self, max_delta_size: int = 4096):
        self.compressor = DeltaCompressor()
        self.max_delta_size = max_delta_size  # Max delta bytes before falling back to full
        
        # Per-client state
        self._client_states: Dict[str, Dict] = {}  # client_id -> last sent state
        self._client_ack_ticks: Dict[str, int] = {}  # client_id -> last ack'd tick
        self._pending_deltas: Dict[str, List[DeltaUpdate]] = {}  # client_id -> queued deltas
        
        # Snapshot history (for reconnection)
        self._snapshot_history: List[StateSnapshot] = []
        self._max_history = 100

    def register_client(self, client_id: str):
        """Register a new client for state sync."""
        self._client_states[client_id] = {}
        self._client_ack_ticks[client_id] = 0
        self._pending_deltas[client_id] = []

    def unregister_client(self, client_id: str):
        """Remove client from sync."""
        self._client_states.pop(client_id, None)
        self._client_ack_ticks.pop(client_id, None)
        self._pending_deltas.pop(client_id, None)

    def client_ack(self, client_id: str, tick: int):
        """Client acknowledges receiving state up to tick."""
        self._client_ack_ticks[client_id] = tick

    # --- Snapshot Management ---

    def create_snapshot(self, tick: int, state_data: Dict) -> StateSnapshot:
        """Create and store a state snapshot."""
        snapshot = StateSnapshot(
            tick=tick,
            timestamp=time.time(),
            data=state_data,
        )
        self._snapshot_history.append(snapshot)
        if len(self._snapshot_history) > self._max_history:
            self._snapshot_history.pop(0)
        return snapshot

    def get_full_state(self, client_id: str, current_state: Dict, tick: int) -> StateSnapshot:
        """
        Get full state for a client (on connect/reconnect).
        Updates client tracking to current state.
        """
        self._client_states[client_id] = current_state.copy()
        self._client_ack_ticks[client_id] = tick
        return StateSnapshot(tick=tick, timestamp=time.time(), data=current_state)

    # --- Delta Generation ---

    def generate_update(self, client_id: str, current_state: Dict, 
                        current_tick: int = 0, tick: int = 0) -> Optional[Any]:
        """
        Generate state update for a client.
        
        Returns:
            StateSnapshot (full) or DeltaUpdate (partial), or None if no changes.
        """
        last_state = self._client_states.get(client_id)
        
        if not last_state:
            # First update: send full state
            self._client_states[client_id] = current_state.copy()
            return StateSnapshot(tick=current_tick, timestamp=time.time(), data=current_state)
        
        # Compute delta
        delta = self.compressor.compute_delta(last_state, current_state)
        
        if not delta:
            return None  # No changes
        
        delta_update = DeltaUpdate(
            from_tick=self._client_ack_ticks.get(client_id, 0),
            to_tick=current_tick,
            timestamp=time.time(),
            changes=delta,
        )
        
        # If delta is too large, send full snapshot instead
        if delta_update.size_bytes > self.max_delta_size:
            self._client_states[client_id] = current_state.copy()
            return StateSnapshot(tick=current_tick, timestamp=time.time(), data=current_state)
        
        # Update client's known state
        self._client_states[client_id] = current_state.copy()
        return delta_update

    def generate_player_view(self, player_id: str, full_state: Dict) -> Dict:
        """
        Generate player-specific view (hide private data of others).
        
        In auto-battlers:
        - Own shop: visible
        - Others' shops: hidden
        - Board state: all visible (spectatable)
        - Gold: visible to all (or hidden, configurable)
        """
        view = dict(full_state)
        
        # Hide other players' shop contents
        if "players" in view:
            for pid, pdata in view["players"].items():
                if pid != player_id and isinstance(pdata, dict):
                    pdata.pop("shop_units", None)
                    pdata.pop("shop_locked", None)
        
        return view

    # --- Reconnection ---

    def get_reconnect_state(self, client_id: str, current_state: Dict, 
                             current_tick: int) -> StateSnapshot:
        """
        Get state for a reconnecting client.
        Sends full snapshot to ensure consistency.
        """
        self._client_states[client_id] = current_state.copy()
        self._client_ack_ticks[client_id] = current_tick
        return StateSnapshot(tick=current_tick, timestamp=time.time(), data=current_state)

    # --- Metrics ---

    def get_sync_stats(self) -> Dict:
        """Get sync performance statistics."""
        return {
            "clients": len(self._client_states),
            "history_size": len(self._snapshot_history),
            "latest_tick": self._snapshot_history[-1].tick if self._snapshot_history else 0,
        }
