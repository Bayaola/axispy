import json
import pytest

from core.ecs import World
from core.components import Transform
from core.components.multiplayer import MultiplayerComponent
from core.components.network_identity import NetworkIdentityComponent
from core.components.websocket import WebSocketComponent
from core.multiplayer.protocol import MAX_MESSAGE_BYTES, MessageType, decode_message, encode_message
from core.multiplayer.room import Player, Room


class _FakeWebSocket(WebSocketComponent):
    def __init__(self):
        super().__init__(mode=WebSocketComponent.MODE_SERVER, autostart=False)
        self.inbox_queue = []
        self.sent = []
        self.broadcasted = []
        self.sent_to = []
        self._client_ids = [10, 20]
        self._running = True
        self._started = True

    def get_client_ids(self) -> list[int]:
        return list(self._client_ids)

    def start(self):
        self._running = True
        self._started = True

    def stop(self):
        self._running = False
        self._started = False

    def poll(self):
        items = list(self.inbox_queue)
        self.inbox_queue.clear()
        return items

    def send(self, message: str):
        self.sent.append(message)

    def broadcast(self, message: str):
        self.broadcasted.append(message)

    def send_to(self, client_id: int, message: str):
        self.sent_to.append((client_id, message))


def _make_host_world():
    world = World()
    ent = world.create_entity("NetMgr")
    ws = _FakeWebSocket()
    ws.entity = ent
    ent.components[WebSocketComponent] = ws
    mp = MultiplayerComponent(player_name="HostPlayer", max_players=4)
    ent.add_component(mp)
    mp.host_game("TestRoom")
    p1 = Player(player_id="p1", name="Alice", client_id=10, is_host=False)
    p2 = Player(player_id="p2", name="Bob", client_id=20, is_host=False)
    mp.room.add_player(p1)
    mp.room.add_player(p2)
    return world, ent, ws, mp, p1, p2


class TestMultiplayerProtocolSecurity:
    def test_decode_rejects_oversized_and_malformed_messages(self):
        assert decode_message("not-json") is None
        assert decode_message('["list"]') is None
        assert decode_message('{"d": {}}') is None
        oversized = "x" * (MAX_MESSAGE_BYTES + 10)
        assert decode_message(oversized) is None

        valid = decode_message(json.dumps({"t": MessageType.RPC_CALL, "from": 123, "d": "bad"}))
        assert valid is not None
        assert valid["sender"] == ""
        assert valid["data"] == {}


class TestMultiplayerServerAuthority:
    def test_host_rejects_unauthenticated_and_host_only_client_messages(self):
        world, _, ws, mp, _, _ = _make_host_world()
        spawns = []
        starts = []
        world.events.subscribe("mp_spawn", lambda d: spawns.append(d))
        world.events.subscribe("mp_game_started", lambda d: starts.append(d))

        # Unauthenticated client 999 sends RPC -> ignored
        rpcs = []
        mp.register_rpc("hit", lambda sender, args: rpcs.append((sender, args)))
        ws.inbox_queue.append((999, encode_message(MessageType.RPC_CALL, {"method": "hit", "args": {}}, "p1")))
        # Authenticated client tries to forge GAME_START, SPAWN_ENTITY, OWNERSHIP_TRANSFER
        ws.inbox_queue.append((10, encode_message(MessageType.GAME_START, {}, "host")))
        ws.inbox_queue.append((10, encode_message(MessageType.SPAWN_ENTITY, {"net_id": "x"}, "host")))
        ws.inbox_queue.append((10, encode_message(MessageType.DESPAWN_ENTITY, {"net_id": "x"}, "host")))

        mp.poll()
        assert rpcs == []
        assert mp.room.started is False
        assert starts == []
        assert spawns == []

    def test_host_overrides_spoofed_rpc_sender_and_blocks_blind_broadcast(self):
        world, _, ws, mp, p1, p2 = _make_host_world()
        received = []
        mp.register_rpc("shoot", lambda sender, args: received.append((sender, args)))

        # p1 (client_id=10) spoofs sender="p2" and asks to target="all"
        ws.inbox_queue.append((10, encode_message(
            MessageType.RPC_CALL,
            {"method": "shoot", "args": {"dmg": 50}, "target": "all"},
            sender_id="p2",
        )))
        mp.poll()

        # Host receives authenticated sender_id="p1" (not spoofed "p2")
        assert received == [("p1", {"dmg": 50})]
        # By default allow_client_rpc_relay is False, so p2 did NOT receive a blind relay
        assert ws.broadcasted == []
        assert ws.sent_to == []

        # When explicitly whitelisted via register_relay_rpc, host relays with verified "p1" sender
        mp.register_relay_rpc("shoot")
        ws.inbox_queue.append((10, encode_message(
            MessageType.RPC_CALL,
            {"method": "shoot", "args": {"dmg": 25}, "target": "all"},
            sender_id="host",
        )))
        mp.poll()
        # Host broadcast excluded sender (client_id=10) -> sent_to Bob (20) only
        assert len(ws.sent_to) == 1
        cid, payload = ws.sent_to[0]
        assert cid == 20
        decoded = decode_message(payload)
        assert decoded["sender"] == "p1"

    def test_host_enforces_authenticated_player_ready_and_deduplicates_join_ids(self):
        world, _, ws, mp, p1, p2 = _make_host_world()

        # p1 tries to mark p2 ready -> host enforces p1's ready state instead
        ws.inbox_queue.append((10, encode_message(
            MessageType.PLAYER_READY,
            {"player_id": "p2", "ready": True},
            sender_id="p2",
        )))
        mp.poll()
        assert p1.is_ready is True
        assert p2.is_ready is False

        # New client 30 tries to hijack host ID or p1's ID -> host assigns fresh unique ID
        ws.inbox_queue.append((30, encode_message(
            MessageType.JOIN_REQUEST,
            {"player_id": "p1", "player_name": "EvilDup"},
        )))
        mp.poll()
        assigned = mp.room.get_player_by_client(30)
        assert assigned is not None
        assert assigned.id not in ("p1", "p2", mp.local_player_id)
        assert mp.room.get_player("p1") is p1  # p1 untouched

    def test_host_enforces_ownership_on_state_update_and_despawn(self):
        world, _, ws, mp, p1, p2 = _make_host_world()
        sync_events = []
        world.events.subscribe("mp_state_sync", lambda d: sync_events.append(d))

        actor = world.create_entity("Actor")
        actor.add_component(Transform(0.0, 0.0))
        nid = actor.add_component(NetworkIdentityComponent(network_id="ent_1", owner_id="p1"))

        # Bob (client_id=20) tries to spoof state for ent_1 owned by Alice ("p1")
        ws.inbox_queue.append((20, encode_message(
            MessageType.STATE_UPDATE,
            {"net_id": "ent_1", "state": {"x": 999.0}},
            sender_id="p1",
        )))
        mp.poll()
        world.events.dispatch_pending()
        assert sync_events == []

        # Alice (client_id=10) updates ent_1 -> accepted and relayed to Bob (client_id=20)
        ws.inbox_queue.append((10, encode_message(
            MessageType.STATE_UPDATE,
            {"net_id": "ent_1", "state": {"x": 42.0}},
            sender_id="p1",
        )))
        mp.poll()
        world.events.dispatch_pending()
        assert len(sync_events) == 1
        assert sync_events[0]["state"]["x"] == pytest.approx(42.0)
        assert len(ws.sent_to) == 1
        assert ws.sent_to[0][0] == 20

    def test_network_identity_interpolates_angles_shortest_path(self):
        world = World()
        ent = world.create_entity("Spinner")
        tr = ent.add_component(Transform(0.0, 0.0, rotation=350.0))
        nid = ent.add_component(NetworkIdentityComponent(network_id="spin1", owner_id="other"))
        nid._remote_x = 0.0
        nid._remote_y = 0.0
        nid._remote_rotation = 10.0
        nid._has_remote_state = True
        nid._lerp_speed = 10.0

        nid._interpolate_transform(0.05)  # t = 0.5 -> +10 deg from 350 -> 0/360
        assert tr.rotation == pytest.approx(0.0, abs=1e-6) or tr.rotation == pytest.approx(360.0, abs=1e-6)
