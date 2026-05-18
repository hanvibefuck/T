"""
Network Protocol
================
Defines the message format and types for client-server communication.

Transport: WebSocket (reliable, ordered) for game state
           UDP (optional, for real-time combat updates)

Message format:
  [type: u8][sequence: u32][timestamp: u64][payload_length: u16][payload: bytes]

All messages are JSON-serializable for simplicity.
Production would use protobuf/flatbuffers for efficiency.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Dict, List, Optional, Any
import json
import time
import struct


class MessageType(IntEnum):
    """All message types in the protocol."""
    # Connection
    CONNECT = 1
    CONNECT_ACK = 2
    DISCONNECT = 3
    HEARTBEAT = 4
    HEARTBEAT_ACK = 5
    
    # Lobby
    QUEUE_JOIN = 10
    QUEUE_LEAVE = 11
    QUEUE_STATUS = 12
    LOBBY_FOUND = 13
    READY_CHECK = 14
    READY_CONFIRM = 15
    READY_DECLINE = 16
    GAME_STARTING = 17
    
    # Game State (server -> client)
    STATE_FULL = 20          # Full state snapshot
    STATE_DELTA = 21         # Delta update
    PHASE_CHANGE = 22
    ROUND_START = 23
    COMBAT_START = 24
    COMBAT_END = 25
    GAME_OVER = 26
    
    # Player Actions (client -> server)
    ACTION_PLACE_UNIT = 30
    ACTION_MOVE_UNIT = 31
    ACTION_SELL_UNIT = 32
    ACTION_BUY_UNIT = 33
    ACTION_BUY_XP = 34
    ACTION_REFRESH_SHOP = 35
    ACTION_LOCK_SHOP = 36
    ACTION_EQUIP_ITEM = 37
    ACTION_SWAP_UNITS = 38
    
    # Combat Events (server -> client)
    EVENT_UNIT_ATTACK = 40
    EVENT_UNIT_ABILITY = 41
    EVENT_UNIT_DAMAGE = 42
    EVENT_UNIT_DEATH = 43
    EVENT_UNIT_MOVE = 44
    EVENT_UNIT_HEAL = 45
    EVENT_EFFECT_APPLIED = 46
    
    # Economy Events
    EVENT_GOLD_CHANGE = 50
    EVENT_SHOP_UPDATE = 51
    EVENT_LEVEL_UP = 52
    EVENT_UNIT_UPGRADE = 53
    
    # Player Events
    EVENT_PLAYER_DAMAGE = 60
    EVENT_PLAYER_ELIMINATED = 61
    EVENT_PLACEMENT = 62
    
    # System
    ERROR = 90
    PING = 91
    PONG = 92
    RECONNECT = 93
    RECONNECT_STATE = 94


@dataclass
class Message:
    """A network message."""
    msg_type: MessageType
    payload: Dict[str, Any] = field(default_factory=dict)
    sequence: int = 0
    timestamp: float = 0.0
    sender_id: Optional[str] = None
    
    # Delivery metadata
    reliable: bool = True  # Must be acknowledged
    ordered: bool = True   # Must arrive in order
    
    def __post_init__(self):
        if self.timestamp == 0.0:
            self.timestamp = time.time()

    def serialize(self) -> bytes:
        """Serialize message to bytes."""
        data = {
            "t": int(self.msg_type),
            "s": self.sequence,
            "ts": self.timestamp,
            "p": self.payload,
        }
        if self.sender_id:
            data["from"] = self.sender_id
        return json.dumps(data, separators=(',', ':')).encode('utf-8')

    @classmethod
    def deserialize(cls, data: bytes) -> "Message":
        """Deserialize message from bytes."""
        obj = json.loads(data.decode('utf-8'))
        return cls(
            msg_type=MessageType(obj["t"]),
            sequence=obj.get("s", 0),
            timestamp=obj.get("ts", 0.0),
            payload=obj.get("p", {}),
            sender_id=obj.get("from"),
        )

    def to_dict(self) -> Dict:
        """Convert to dict for logging/debugging."""
        return {
            "type": self.msg_type.name,
            "seq": self.sequence,
            "payload": self.payload,
        }


class MessageEncoder:
    """
    Encodes game events into network messages.
    Handles batching multiple events into single packets.
    """

    def __init__(self):
        self._sequence: int = 0

    def next_sequence(self) -> int:
        self._sequence += 1
        return self._sequence

    def encode_state_full(self, state_data: Dict, target_player: str) -> Message:
        """Encode a full state snapshot."""
        return Message(
            msg_type=MessageType.STATE_FULL,
            payload=state_data,
            sequence=self.next_sequence(),
        )

    def encode_state_delta(self, delta: Dict) -> Message:
        """Encode a delta state update."""
        return Message(
            msg_type=MessageType.STATE_DELTA,
            payload=delta,
            sequence=self.next_sequence(),
        )

    def encode_combat_events(self, events: List[Dict]) -> Message:
        """Batch multiple combat events into one message."""
        return Message(
            msg_type=MessageType.STATE_DELTA,
            payload={"events": events, "batch": True},
            sequence=self.next_sequence(),
        )

    def encode_action_response(self, success: bool, action_type: str, 
                                details: Optional[Dict] = None) -> Message:
        """Response to a player action."""
        return Message(
            msg_type=MessageType.STATE_DELTA,
            payload={
                "action_response": True,
                "success": success,
                "action": action_type,
                "details": details or {},
            },
            sequence=self.next_sequence(),
        )

    def encode_error(self, error_code: str, message: str) -> Message:
        """Encode an error message."""
        return Message(
            msg_type=MessageType.ERROR,
            payload={"code": error_code, "message": message},
            sequence=self.next_sequence(),
        )


class MessageDecoder:
    """Decodes incoming messages and validates them."""

    # Valid client -> server message types
    VALID_CLIENT_MESSAGES = {
        MessageType.CONNECT,
        MessageType.DISCONNECT,
        MessageType.HEARTBEAT,
        MessageType.QUEUE_JOIN,
        MessageType.QUEUE_LEAVE,
        MessageType.READY_CONFIRM,
        MessageType.READY_DECLINE,
        MessageType.ACTION_PLACE_UNIT,
        MessageType.ACTION_MOVE_UNIT,
        MessageType.ACTION_SELL_UNIT,
        MessageType.ACTION_BUY_UNIT,
        MessageType.ACTION_BUY_XP,
        MessageType.ACTION_REFRESH_SHOP,
        MessageType.ACTION_LOCK_SHOP,
        MessageType.ACTION_EQUIP_ITEM,
        MessageType.ACTION_SWAP_UNITS,
        MessageType.PING,
        MessageType.RECONNECT,
    }

    def decode(self, data: bytes) -> Optional[Message]:
        """Decode and validate an incoming message."""
        try:
            msg = Message.deserialize(data)
            if msg.msg_type not in self.VALID_CLIENT_MESSAGES:
                return None
            return msg
        except (json.JSONDecodeError, KeyError, ValueError):
            return None

    def validate_action(self, msg: Message) -> bool:
        """Validate that an action message has required fields."""
        if msg.msg_type == MessageType.ACTION_PLACE_UNIT:
            return all(k in msg.payload for k in ["unit_id", "col", "row"])
        elif msg.msg_type == MessageType.ACTION_MOVE_UNIT:
            return all(k in msg.payload for k in ["unit_id", "col", "row"])
        elif msg.msg_type == MessageType.ACTION_BUY_UNIT:
            return "shop_index" in msg.payload
        elif msg.msg_type == MessageType.ACTION_SELL_UNIT:
            return "unit_id" in msg.payload
        return True  # Other actions don't need specific fields


class Protocol:
    """Top-level protocol handler combining encoder/decoder."""

    def __init__(self):
        self.encoder = MessageEncoder()
        self.decoder = MessageDecoder()

    def create_message(self, msg_type: MessageType, payload: Dict = None, 
                       sender_id: str = None) -> Message:
        return Message(
            msg_type=msg_type,
            payload=payload or {},
            sequence=self.encoder.next_sequence(),
            sender_id=sender_id,
        )

    def decode_message(self, data: bytes) -> Optional[Message]:
        return self.decoder.decode(data)

    def encode_message(self, msg: Message) -> bytes:
        return msg.serialize()
