"""
Client Proxy (Client-side networking)
======================================
Client-side network handler that communicates with the game server.

Responsibilities:
- Maintain WebSocket connection
- Send player actions
- Receive and apply state updates
- Client-side prediction (optimistic updates)
- Reconnection handling
- Latency tracking
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Callable, Any
from enum import Enum, auto
import time
import logging

from .protocol import Protocol, Message, MessageType

logger = logging.getLogger(__name__)


class ConnectionState(Enum):
    DISCONNECTED = auto()
    CONNECTING = auto()
    CONNECTED = auto()
    RECONNECTING = auto()
    ERROR = auto()


@dataclass
class PendingAction:
    """An action sent to server awaiting confirmation."""
    action_id: int
    msg_type: MessageType
    payload: Dict
    sent_time: float
    predicted_state: Optional[Dict] = None  # Optimistic local state
    confirmed: bool = False
    rejected: bool = False


class ClientProxy:
    """
    Client-side networking proxy.
    
    Handles:
    - Sending actions to server
    - Receiving state updates
    - Client-side prediction with reconciliation
    - Connection management
    - Ping/latency measurement
    """

    def __init__(self, player_id: str):
        self.player_id = player_id
        self.protocol = Protocol()
        
        # Connection state
        self.state = ConnectionState.DISCONNECTED
        self.server_url: str = ""
        self.session_token: Optional[str] = None
        
        # State
        self._local_state: Dict = {}  # Latest known game state
        self._server_tick: int = 0
        
        # Pending actions (for prediction/reconciliation)
        self._pending_actions: List[PendingAction] = []
        self._action_counter: int = 0
        
        # Callbacks
        self._on_state_update: Optional[Callable[[Dict], None]] = None
        self._on_event: Optional[Callable[[MessageType, Dict], None]] = None
        self._on_connection_change: Optional[Callable[[ConnectionState], None]] = None
        
        # Latency tracking
        self._ping_sent_time: float = 0.0
        self._latency_ms: float = 0.0
        self._latency_history: List[float] = []
        self._ping_interval: float = 2.0
        self._last_ping_time: float = 0.0
        
        # Message queue (outgoing, to be sent via WebSocket)
        self._outbox: List[bytes] = []
        
        # Reconnection
        self._reconnect_attempts: int = 0
        self._max_reconnect_attempts: int = 5
        self._reconnect_delay: float = 1.0

    # --- Connection ---

    def connect(self, server_url: str, token: str = ""):
        """Initiate connection to server."""
        self.server_url = server_url
        self.session_token = token
        self.state = ConnectionState.CONNECTING
        self._notify_connection_change()
        
        # Send connect message
        msg = Message(
            msg_type=MessageType.CONNECT,
            payload={"player_id": self.player_id, "token": token},
        )
        self._send(msg)

    def disconnect(self):
        """Disconnect from server."""
        msg = Message(msg_type=MessageType.DISCONNECT, payload={})
        self._send(msg)
        self.state = ConnectionState.DISCONNECTED
        self._notify_connection_change()

    def reconnect(self):
        """Attempt to reconnect."""
        if self._reconnect_attempts >= self._max_reconnect_attempts:
            self.state = ConnectionState.ERROR
            self._notify_connection_change()
            return
        
        self._reconnect_attempts += 1
        self.state = ConnectionState.RECONNECTING
        self._notify_connection_change()
        
        msg = Message(
            msg_type=MessageType.RECONNECT,
            payload={"player_id": self.player_id, "token": self.session_token or ""},
        )
        self._send(msg)

    # --- Actions (Client -> Server) ---

    def send_action(self, action_type: MessageType, payload: Dict,
                    predicted_state: Optional[Dict] = None) -> int:
        """
        Send a player action to the server.
        
        Supports client-side prediction:
        - If predicted_state is provided, apply it locally immediately
        - Server will confirm or reject, triggering reconciliation
        
        Returns action_id for tracking.
        """
        self._action_counter += 1
        action_id = self._action_counter
        
        # Create and send message
        payload["action_id"] = action_id
        msg = Message(msg_type=action_type, payload=payload)
        self._send(msg)
        
        # Track pending action
        pending = PendingAction(
            action_id=action_id,
            msg_type=action_type,
            payload=payload,
            sent_time=time.time(),
            predicted_state=predicted_state,
        )
        self._pending_actions.append(pending)
        
        # Apply prediction locally
        if predicted_state:
            self._apply_prediction(predicted_state)
        
        return action_id

    def place_unit(self, unit_id: str, col: int, row: int) -> int:
        """Send place unit action."""
        return self.send_action(MessageType.ACTION_PLACE_UNIT, {
            "unit_id": unit_id, "col": col, "row": row
        })

    def move_unit(self, unit_id: str, col: int, row: int) -> int:
        """Send move unit action."""
        return self.send_action(MessageType.ACTION_MOVE_UNIT, {
            "unit_id": unit_id, "col": col, "row": row
        })

    def buy_unit(self, shop_index: int) -> int:
        """Send buy unit action."""
        return self.send_action(MessageType.ACTION_BUY_UNIT, {
            "shop_index": shop_index
        })

    def sell_unit(self, unit_id: str) -> int:
        """Send sell unit action."""
        return self.send_action(MessageType.ACTION_SELL_UNIT, {
            "unit_id": unit_id
        })

    def buy_xp(self) -> int:
        """Send buy XP action."""
        return self.send_action(MessageType.ACTION_BUY_XP, {})

    def refresh_shop(self) -> int:
        """Send refresh shop action."""
        return self.send_action(MessageType.ACTION_REFRESH_SHOP, {})

    def lock_shop(self) -> int:
        """Send lock shop action."""
        return self.send_action(MessageType.ACTION_LOCK_SHOP, {})

    # --- Receiving (Server -> Client) ---

    def handle_message(self, raw_data: bytes):
        """
        Handle an incoming message from the server.
        Called by the WebSocket transport layer.
        """
        try:
            msg = Message.deserialize(raw_data)
        except Exception as e:
            logger.error(f"Failed to deserialize message: {e}")
            return
        
        # Handle by type
        if msg.msg_type == MessageType.CONNECT_ACK:
            self._handle_connect_ack(msg)
        elif msg.msg_type == MessageType.STATE_FULL:
            self._handle_full_state(msg)
        elif msg.msg_type == MessageType.STATE_DELTA:
            self._handle_delta(msg)
        elif msg.msg_type == MessageType.RECONNECT_STATE:
            self._handle_reconnect_state(msg)
        elif msg.msg_type == MessageType.PONG:
            self._handle_pong(msg)
        elif msg.msg_type == MessageType.HEARTBEAT_ACK:
            pass  # Just confirms connection alive
        elif msg.msg_type == MessageType.ERROR:
            self._handle_error(msg)
        elif msg.msg_type.value >= 40:
            # Game events
            self._handle_game_event(msg)

    def _handle_connect_ack(self, msg: Message):
        """Server confirmed connection."""
        self.state = ConnectionState.CONNECTED
        self._reconnect_attempts = 0
        self._notify_connection_change()
        logger.info(f"Connected to game: {msg.payload.get('game_id')}")

    def _handle_full_state(self, msg: Message):
        """Received full state snapshot."""
        self._local_state = msg.payload
        self._server_tick = msg.sequence
        
        # Clear pending actions (server state is authoritative)
        self._pending_actions.clear()
        
        if self._on_state_update:
            self._on_state_update(self._local_state)

    def _handle_delta(self, msg: Message):
        """Received delta state update."""
        # Check for action response
        if msg.payload.get("action_response"):
            self._handle_action_response(msg)
            return
        
        # Check for batched events
        if msg.payload.get("batch"):
            for event in msg.payload.get("events", []):
                if self._on_event:
                    self._on_event(MessageType.STATE_DELTA, event)
            return
        
        # Apply delta to local state (simplified - full impl uses DeltaCompressor)
        delta = msg.payload
        if "added" in delta:
            self._local_state.update(delta["added"])
        if "updated" in delta:
            for key, value in delta["updated"].items():
                if isinstance(value, dict) and key in self._local_state:
                    self._local_state[key].update(value)
                else:
                    self._local_state[key] = value
        if "removed" in delta:
            for key in delta["removed"]:
                self._local_state.pop(key, None)
        
        if self._on_state_update:
            self._on_state_update(self._local_state)

    def _handle_reconnect_state(self, msg: Message):
        """Received full state on reconnection."""
        self._local_state = msg.payload
        self.state = ConnectionState.CONNECTED
        self._pending_actions.clear()
        self._notify_connection_change()
        
        if self._on_state_update:
            self._on_state_update(self._local_state)

    def _handle_action_response(self, msg: Message):
        """Handle server response to a player action."""
        action_id = msg.payload.get("details", {}).get("action_id")
        success = msg.payload.get("success", False)
        
        # Find pending action
        for pending in self._pending_actions:
            if pending.action_id == action_id:
                if success:
                    pending.confirmed = True
                else:
                    pending.rejected = True
                    # Rollback prediction
                    self._rollback_prediction(pending)
                break
        
        # Clean up confirmed/rejected actions
        self._pending_actions = [
            a for a in self._pending_actions
            if not a.confirmed and not a.rejected
        ]

    def _handle_pong(self, msg: Message):
        """Calculate latency from pong response."""
        client_time = msg.payload.get("client_time", 0)
        if client_time > 0:
            rtt = (time.time() - client_time) * 1000
            self._latency_ms = rtt / 2
            self._latency_history.append(self._latency_ms)
            if len(self._latency_history) > 20:
                self._latency_history.pop(0)

    def _handle_error(self, msg: Message):
        """Handle server error."""
        logger.error(f"Server error: {msg.payload.get('code')} - {msg.payload.get('message')}")

    def _handle_game_event(self, msg: Message):
        """Handle game events (combat, economy, etc.)."""
        if self._on_event:
            self._on_event(msg.msg_type, msg.payload)

    # --- Prediction ---

    def _apply_prediction(self, predicted_state: Dict):
        """Apply predicted state change locally."""
        self._local_state.update(predicted_state)
        if self._on_state_update:
            self._on_state_update(self._local_state)

    def _rollback_prediction(self, action: PendingAction):
        """Rollback a rejected prediction (server will send correct state)."""
        logger.debug(f"Rolling back action {action.action_id} ({action.msg_type.name})")
        # Full state will be corrected by next server update

    # --- Ping ---

    def send_ping(self):
        """Send ping for latency measurement."""
        msg = Message(
            msg_type=MessageType.PING,
            payload={"time": time.time()},
        )
        self._send(msg)
        self._last_ping_time = time.time()

    # --- Update Loop ---

    def update(self, delta_time: float):
        """
        Client network update tick.
        Called each frame/tick on client side.
        """
        if self.state != ConnectionState.CONNECTED:
            return
        
        # Periodic ping
        if time.time() - self._last_ping_time > self._ping_interval:
            self.send_ping()
        
        # Timeout detection
        # (In production, check if no server messages received for too long)
        
        # Clean up old pending actions
        now = time.time()
        self._pending_actions = [
            a for a in self._pending_actions
            if now - a.sent_time < 5.0  # 5 second timeout
        ]

    # --- Callbacks ---

    def on_state_update(self, callback: Callable[[Dict], None]):
        """Register callback for state updates."""
        self._on_state_update = callback

    def on_event(self, callback: Callable[[MessageType, Dict], None]):
        """Register callback for game events."""
        self._on_event = callback

    def on_connection_change(self, callback: Callable[[ConnectionState], None]):
        """Register callback for connection state changes."""
        self._on_connection_change = callback

    # --- Internal ---

    def _send(self, msg: Message):
        """Queue message for sending."""
        data = msg.serialize()
        self._outbox.append(data)

    def _notify_connection_change(self):
        """Notify listeners of connection state change."""
        if self._on_connection_change:
            self._on_connection_change(self.state)

    def get_outbox(self) -> List[bytes]:
        """Get all queued outgoing messages (for transport layer to send)."""
        messages = self._outbox.copy()
        self._outbox.clear()
        return messages

    # --- Properties ---

    @property
    def latency(self) -> float:
        """Current latency in ms."""
        return self._latency_ms

    @property
    def avg_latency(self) -> float:
        """Average latency in ms."""
        if not self._latency_history:
            return 0.0
        return sum(self._latency_history) / len(self._latency_history)

    @property
    def local_state(self) -> Dict:
        """Current local game state."""
        return self._local_state

    @property
    def is_connected(self) -> bool:
        return self.state == ConnectionState.CONNECTED
