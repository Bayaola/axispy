"""
Multiplayer protocol definitions.
Defines message types and serialization for network communication.
"""
import json
import time


MAX_MESSAGE_BYTES = 256 * 1024


class MessageType:
    # Connection
    JOIN_REQUEST = "join_request"
    JOIN_ACCEPTED = "join_accepted"
    JOIN_REJECTED = "join_rejected"
    PLAYER_JOINED = "player_joined"
    PLAYER_LEFT = "player_left"
    DISCONNECT = "disconnect"

    # Lobby
    LOBBY_STATE = "lobby_state"
    PLAYER_READY = "player_ready"
    GAME_START = "game_start"

    # State sync
    STATE_SYNC = "state_sync"
    STATE_UPDATE = "state_update"
    SPAWN_ENTITY = "spawn_entity"
    DESPAWN_ENTITY = "despawn_entity"
    OWNERSHIP_TRANSFER = "ownership_transfer"

    # RPC
    RPC_CALL = "rpc_call"

    # Ping
    PING = "ping"
    PONG = "pong"

    # Custom
    CUSTOM = "custom"


def encode_message(msg_type: str, data: dict = None, sender_id: str = "") -> str:
    """Encode a multiplayer message to JSON string."""
    msg = {
        "t": msg_type,
        "ts": time.time(),
    }
    if sender_id:
        msg["from"] = sender_id
    if data:
        msg["d"] = data
    return json.dumps(msg, separators=(",", ":"))


def decode_message(raw: str) -> dict | None:
    """Decode a JSON string to a validated multiplayer message dict."""
    if not isinstance(raw, str) or len(raw.encode("utf-8", errors="ignore")) > MAX_MESSAGE_BYTES:
        return None
    try:
        msg = json.loads(raw)
        if not isinstance(msg, dict):
            return None
        msg_type = msg.get("t", "")
        if not isinstance(msg_type, str) or not msg_type:
            return None
        sender = msg.get("from", "")
        if not isinstance(sender, str):
            sender = ""
        data = msg.get("d", {})
        if not isinstance(data, dict):
            data = {}
        return {
            "type": msg_type,
            "timestamp": msg.get("ts", 0),
            "sender": sender,
            "data": data,
        }
    except (json.JSONDecodeError, TypeError, AttributeError):
        return None
