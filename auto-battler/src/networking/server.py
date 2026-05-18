"""
Game Server
============
Authoritative game server handling client connections, input processing,
and state distribution.

Architecture:
- One GameServer per active game (8 players)
- Manages WebSocket connections
- Processes client inputs -> game loop commands
- Distributes state updates to clients
- Handles disconnection/reconnection

Anti-cheat:
- Server validates ALL actions
- Client never has authority
- Rate limiting on actions
- Input sanity checks
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Callable, Set
from enum import Enum, auto
import time
import logging

from .protocol import Protocol, Message, MessageType, MessageEncoder
from .state_sync import StateSyncManager, StateSnapshot, DeltaUpdate

logger = logging.getLogger(__name__)


class ClientState(Enum):
    """Connection state of a client."""
    CONNECTING = auto()
    CONNECTED = auto()
    IN_GAME = auto()
    DISCONNECTED = auto()
    RECONNECTING = auto()


@dataclass
class ClientSession:
    """Represents a connected client's session."""
    client_id: str
    player_id: str
    state: ClientState = ClientState.CONNECTING
    
    # Connection info
    connected_at: float = field(default_factory=time.time)
    last_heartbeat: float = field(default_factory=time.time)
    last_message_time: float = field(default_factory=time.time)
    
    # Network metrics
    latency_ms: float = 0.0
    latency_samples: List[float] = field(default_factory=list)
    packets_sent: int = 0
    packets_received: int = 0
    bytes_sent: int = 0
    bytes_received: int = 0
    
    # Rate limiting
    actions_this_second: int = 0
    actions_reset_time: float = field(default_factory=time.time)
    max_actions_per_second: int = 30
    
    # Sequence tracking
    last_sequence_sent: int = 0
    last_sequence_received: int = 0
    
    # Reconnection
    disconnect_time: Optional[float] = None
    reconnect_token: Optional[str] = None
    max_reconnect_time: float = 120.0  # 2 minutes to reconnect
    
    @property
    def is_connected(self) -> bool:
        return self.state in {ClientState.CONNECTED, ClientState.IN_GAME}
    
    @property
    def is_timed_out(self) -> bool:
        """Check if client hasn't sent heartbeat in too long."""
        return (time.time() - self.last_heartbeat) > 10.0
    
    @property
    def can_reconnect(self) -> bool:
        if not self.disconnect_time:
            return False
        return (time.time() - self.disconnect_time) < self.max_reconnect_time
    
    @property
    def avg_latency_ms(self) -> float:
        if not self.latency_samples:
            return 0.0
        return sum(self.latency_samples) / len(self.latency_samples)
    
    def record_latency(self, latency_ms: float):
        """Record a latency sample."""
        self.latency_samples.append(latency_ms)
        if len(self.latency_samples) > 20:
            self.latency_samples.pop(0)
        self.latency_ms = self.avg_latency_ms
    
    def check_rate_limit(self) -> bool:
        """Check if client is within rate limit. Returns True if allowed."""
        now = time.time()
        if now - self.actions_reset_time >= 1.0:
            self.actions_this_second = 0
            self.actions_reset_time = now
        
        if self.actions_this_second >= self.max_actions_per_second:
            return False
        
        self.actions_this_second += 1
        return True
    
    def serialize(self) -> Dict:
        return {
            "client_id": self.client_id,
            "player_id": self.player_id,
            "state": self.state.name,
            "latency_ms": round(self.latency_ms, 1),
            "packets_sent": self.packets_sent,
            "packets_received": self.packets_received,
        }


class GameServer:
    """
    Authoritative game server for one game instance.
    
    Responsibilities:
    - Accept/manage client connections
    - Validate and process player actions
    - Distribute state updates
    - Handle disconnection/reconnection
    - Anti-cheat validation
    """

    def __init__(self, game_id: str, max_players: int = 8):
        self.game_id = game_id
        self.max_players = max_players
        
        # Protocol
        self.protocol = Protocol()
        
        # Clients
        self._sessions: Dict[str, ClientSession] = {}
        self._player_to_client: Dict[str, str] = {}  # player_id -> client_id
        
        # State sync
        self.state_sync = StateSyncManager()
        
        # Message queue (outgoing)
        self._outbox: Dict[str, List[Message]] = {}  # client_id -> messages to send
        
        # Action handlers (registered by game logic)
        self._action_handlers: Dict[MessageType, Callable] = {}
        
        # Server metrics
        self._tick_count: int = 0
        self._start_time: float = time.time()
        self._total_messages_processed: int = 0
        
        # Config
        self.heartbeat_interval = 5.0
        self.disconnect_timeout = 10.0
        self.state_sync_rate = 4  # Sync state every N ticks

    # --- Connection Management ---

    def connect_client(self, client_id: str, player_id: str) -> ClientSession:
        """Accept a new client connection."""
        session = ClientSession(
            client_id=client_id,
            player_id=player_id,
            state=ClientState.CONNECTED,
        )
        self._sessions[client_id] = session
        self._player_to_client[player_id] = client_id
        self._outbox[client_id] = []
        
        # Register for state sync
        self.state_sync.register_client(client_id)
        
        logger.info(f"Client connected: {client_id} (player: {player_id})")
        
        # Send connect ack
        self._queue_message(client_id, Message(
            msg_type=MessageType.CONNECT_ACK,
            payload={"player_id": player_id, "game_id": self.game_id},
        ))
        
        return session

    def disconnect_client(self, client_id: str, reason: str = ""):
        """Handle client disconnection."""
        session = self._sessions.get(client_id)
        if not session:
            return
        
        session.state = ClientState.DISCONNECTED
        session.disconnect_time = time.time()
        
        logger.info(f"Client disconnected: {client_id} (reason: {reason})")
        
        # Notify other clients
        self._broadcast(Message(
            msg_type=MessageType.DISCONNECT,
            payload={"player_id": session.player_id, "reason": reason},
        ), exclude={client_id})

    def reconnect_client(self, client_id: str, player_id: str) -> Optional[ClientSession]:
        """Handle client reconnection."""
        # Find existing session
        old_client_id = self._player_to_client.get(player_id)
        if not old_client_id:
            return None
        
        old_session = self._sessions.get(old_client_id)
        if not old_session or not old_session.can_reconnect:
            return None
        
        # Update session
        old_session.state = ClientState.IN_GAME
        old_session.last_heartbeat = time.time()
        old_session.disconnect_time = None
        
        # If new client_id, remap
        if client_id != old_client_id:
            self._sessions[client_id] = old_session
            old_session.client_id = client_id
            del self._sessions[old_client_id]
            self._player_to_client[player_id] = client_id
            self._outbox[client_id] = self._outbox.pop(old_client_id, [])
            self.state_sync.unregister_client(old_client_id)
            self.state_sync.register_client(client_id)
        
        logger.info(f"Client reconnected: {client_id} (player: {player_id})")
        return old_session

    # --- Message Processing ---

    def process_message(self, client_id: str, raw_data: bytes) -> Optional[Message]:
        """
        Process an incoming message from a client.
        Validates, rate-limits, and dispatches.
        """
        session = self._sessions.get(client_id)
        if not session:
            return None
        
        # Decode message
        msg = self.protocol.decode_message(raw_data)
        if not msg:
            logger.warning(f"Invalid message from {client_id}")
            return None
        
        msg.sender_id = session.player_id
        session.last_message_time = time.time()
        session.packets_received += 1
        session.bytes_received += len(raw_data)
        self._total_messages_processed += 1
        
        # Handle system messages
        if msg.msg_type == MessageType.HEARTBEAT:
            self._handle_heartbeat(session, msg)
            return msg
        
        if msg.msg_type == MessageType.PING:
            self._handle_ping(session, msg)
            return msg
        
        # Rate limit check for actions
        if msg.msg_type.value >= 30 and msg.msg_type.value < 40:
            if not session.check_rate_limit():
                self._queue_message(client_id, self.protocol.encoder.encode_error(
                    "RATE_LIMITED", "Too many actions"
                ))
                return None
        
        # Dispatch to registered handler
        handler = self._action_handlers.get(msg.msg_type)
        if handler:
            handler(session.player_id, msg)
        
        return msg

    def register_action_handler(self, msg_type: MessageType, handler: Callable):
        """Register a handler for a specific message type."""
        self._action_handlers[msg_type] = handler

    # --- State Distribution ---

    def sync_state(self, current_state: Dict, current_tick: int):
        """
        Distribute state updates to all connected clients.
        Called by game loop at sync rate.
        """
        for client_id, session in self._sessions.items():
            if not session.is_connected:
                continue
            
            # Generate player-specific view
            player_view = self.state_sync.generate_player_view(
                session.player_id, current_state
            )
            
            # Generate delta or full update
            update = self.state_sync.generate_update(client_id, player_view, current_tick)
            
            if update is None:
                continue
            
            if isinstance(update, StateSnapshot):
                msg = Message(
                    msg_type=MessageType.STATE_FULL,
                    payload=update.data,
                    sequence=self.protocol.encoder.next_sequence(),
                )
            else:
                msg = Message(
                    msg_type=MessageType.STATE_DELTA,
                    payload=update.changes,
                    sequence=self.protocol.encoder.next_sequence(),
                )
            
            self._queue_message(client_id, msg)

    def send_event(self, event_type: MessageType, payload: Dict,
                   target_players: Optional[List[str]] = None):
        """Send an event to specific players or broadcast."""
        msg = Message(msg_type=event_type, payload=payload,
                     sequence=self.protocol.encoder.next_sequence())
        
        if target_players:
            for pid in target_players:
                client_id = self._player_to_client.get(pid)
                if client_id:
                    self._queue_message(client_id, msg)
        else:
            self._broadcast(msg)

    def send_full_state(self, client_id: str, state: Dict, tick: int):
        """Send full state to a specific client (reconnection)."""
        session = self._sessions.get(client_id)
        if not session:
            return
        
        player_view = self.state_sync.generate_player_view(session.player_id, state)
        snapshot = self.state_sync.get_full_state(client_id, player_view, tick)
        
        msg = Message(
            msg_type=MessageType.RECONNECT_STATE,
            payload=snapshot.data,
            sequence=self.protocol.encoder.next_sequence(),
        )
        self._queue_message(client_id, msg)

    # --- Internal ---

    def _handle_heartbeat(self, session: ClientSession, msg: Message):
        """Process heartbeat and respond."""
        session.last_heartbeat = time.time()
        self._queue_message(session.client_id, Message(
            msg_type=MessageType.HEARTBEAT_ACK,
            payload={"server_time": time.time()},
        ))

    def _handle_ping(self, session: ClientSession, msg: Message):
        """Process ping and respond with pong for latency measurement."""
        self._queue_message(session.client_id, Message(
            msg_type=MessageType.PONG,
            payload={"client_time": msg.payload.get("time", 0)},
        ))
        # Calculate latency if client included timestamp
        if "time" in msg.payload:
            rtt = (time.time() - msg.payload["time"]) * 1000
            if rtt > 0 and rtt < 5000:  # Sanity check
                session.record_latency(rtt / 2)

    def _queue_message(self, client_id: str, msg: Message):
        """Queue a message for sending to a client."""
        if client_id in self._outbox:
            self._outbox[client_id].append(msg)

    def _broadcast(self, msg: Message, exclude: Optional[Set[str]] = None):
        """Broadcast a message to all connected clients."""
        for client_id, session in self._sessions.items():
            if exclude and client_id in exclude:
                continue
            if session.is_connected:
                self._queue_message(client_id, msg)

    def flush_outbox(self, client_id: str) -> List[bytes]:
        """
        Get all pending messages for a client (for actual sending).
        Returns serialized message bytes.
        """
        messages = self._outbox.get(client_id, [])
        self._outbox[client_id] = []
        
        session = self._sessions.get(client_id)
        result = []
        for msg in messages:
            data = msg.serialize()
            result.append(data)
            if session:
                session.packets_sent += 1
                session.bytes_sent += len(data)
        
        return result

    # --- Tick (called by game loop) ---

    def tick(self):
        """
        Server tick: check timeouts, send heartbeats.
        Called every game tick.
        """
        self._tick_count += 1
        now = time.time()
        
        for client_id, session in list(self._sessions.items()):
            if session.state == ClientState.DISCONNECTED:
                # Check reconnect timeout
                if not session.can_reconnect:
                    self._cleanup_session(client_id)
                continue
            
            # Check heartbeat timeout
            if session.is_connected and session.is_timed_out:
                self.disconnect_client(client_id, "heartbeat_timeout")

    def _cleanup_session(self, client_id: str):
        """Fully remove a session that can't reconnect."""
        session = self._sessions.get(client_id)
        if session:
            self._player_to_client.pop(session.player_id, None)
        self._sessions.pop(client_id, None)
        self._outbox.pop(client_id, None)
        self.state_sync.unregister_client(client_id)

    # --- Queries ---

    def get_session(self, client_id: str) -> Optional[ClientSession]:
        return self._sessions.get(client_id)

    def get_connected_players(self) -> List[str]:
        return [s.player_id for s in self._sessions.values() if s.is_connected]

    def get_all_sessions(self) -> Dict[str, ClientSession]:
        return dict(self._sessions)

    def get_server_stats(self) -> Dict:
        connected = sum(1 for s in self._sessions.values() if s.is_connected)
        return {
            "game_id": self.game_id,
            "tick_count": self._tick_count,
            "connected_clients": connected,
            "total_sessions": len(self._sessions),
            "total_messages": self._total_messages_processed,
            "uptime_seconds": time.time() - self._start_time,
        }
