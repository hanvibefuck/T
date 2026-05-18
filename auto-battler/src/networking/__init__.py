"""
Networking Module
=================
Client-server protocol, state synchronization, delta compression, and lag compensation.
"""

from .protocol import Protocol, MessageType, Message, MessageEncoder, MessageDecoder
from .state_sync import StateSyncManager, DeltaCompressor, StateSnapshot
from .server import GameServer, ClientSession
from .client_proxy import ClientProxy, ConnectionState

__all__ = [
    "Protocol", "MessageType", "Message", "MessageEncoder", "MessageDecoder",
    "StateSyncManager", "DeltaCompressor", "StateSnapshot",
    "GameServer", "ClientSession",
    "ClientProxy", "ConnectionState",
]
