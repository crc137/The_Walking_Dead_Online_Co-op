from __future__ import annotations

import tempfile
import unittest
import urllib.error
from pathlib import Path

from companion.companion import RelayClient, post_json, step
from server.relay import Relay, serve
from server.sync import Session, SessionError, parse_outbox, render_inbox

def _pair(session: Session) -> tuple[str, str]:
    host = str(session.join("Игрок 1", 0)["token"])
    guest = str(session.join("Игрок 2", 0)["token"])
    return host, guest

class SyncTests(unittest.TestCase):
    def test_guest_game_follows_the_host(self) -> None:
        session = Session()
        host, guest = _pair(session)
        session.set_scene(host, "drugstore", 1)
        session.set_pose(host, "1,2,3,0,0,0", 1)
        session.set_pose(guest, "9,9,9,0,0,0", 1)
        guest_view = session.view(guest, 1)
        self.assertEqual(guest_view["scene"], "drugstore")
        self.assertEqual(guest_view["pose"], "1,2,3,0,0,0")
        self.assertEqual(guest_view["status"], "follow")
        self.assertEqual(guest_view["lock"], 1)
        self.assertEqual(guest_view["message"], "Игрок 1 управляет")
        self.assertEqual(session.view(host, 1)["pose"], "")

    def test_choice_then_the_other_player_drives(self) -> None:
        session = Session()
        host, guest = _pair(session)
        session.report(host, "d1", ["a", "b"], 1)
        self.assertEqual(session.view(host, 1)["status"], "wait")
        self.assertIn("игрока 1", str(session.view(host, 1)["message"]))
        session.report(guest, "d1", ["a", "b"], 1)
        self.assertEqual(session.view(host, 1)["status"], "your_turn")
        self.assertEqual(session.view(guest, 1)["status"], "their_turn")
        self.assertEqual(session.view(guest, 1)["lock"], 1)
        with self.assertRaises(SessionError):
            session.pick_choice(guest, "d1", "b", 1)
        session.pick_choice(host, "d1", "b", 1)
        self.assertEqual(session.view(guest, 1)["apply"], "b")
        guest_message = session.view(guest, 1)["message"]
        self.assertEqual(guest_message, "Сейчас ход игрока 1")

        session.report(host, "walk", ["only"], 2)
        session.report(guest, "walk", ["only"], 2)
        session.set_pose(guest, "4,5,6,0,1,0", 2)
        session.set_pose(host, "0,0,0,0,0,0", 2)
        self.assertEqual(session.view(host, 2)["status"], "follow")
        self.assertEqual(session.view(host, 2)["pose"], "4,5,6,0,1,0")
        self.assertEqual(session.view(host, 2)["message"], "Игрок 2 управляет")
        session.report(host, "d2", ["c", "d"], 3)
        session.report(guest, "d2", ["c", "d"], 3)
        self.assertEqual(session.view(guest, 3)["status"], "your_turn")
        self.assertEqual(session.view(host, 3)["status"], "their_turn")

    def test_one_option_does_not_pass_control(self) -> None:
        session = Session()
        host, guest = _pair(session)
        session.report(host, "auto", ["only"], 1)
        session.report(guest, "auto", ["only"], 1)
        self.assertEqual(session.view(host, 1)["status"], "drive")
        session.report(host, "d1", ["a", "b"], 1)
        session.report(guest, "d1", ["a", "b"], 1)
        self.assertEqual(session.view(host, 1)["your_turn"], 1)

    def test_different_choices_stay_locked(self) -> None:
        session = Session()
        host, guest = _pair(session)
        session.report(host, "d1", ["a", "b"], 1)
        session.report(guest, "d1", ["a", "c"], 1)
        self.assertEqual(session.view(host, 1)["status"], "desync")
        with self.assertRaises(SessionError):
            session.pick_choice(host, "d1", "a", 1)

    def test_inbox_text(self) -> None:
        session = Session()
        host, guest = _pair(session)
        session.set_scene(host, "camp", 1)
        text = render_inbox(session.view(guest, 1))
        self.assertIn("scene=camp\n", text)
        self.assertIn("status=follow\n", text)
        events = parse_outbox("1\tscene\tcamp\n2\tpose\t1,2,3,0,0,0\n3\topen\td1\ta\tb\n")
        self.assertEqual(events[0]["scene"], "camp")
        self.assertEqual(events[2]["choices"], ["a", "b"])

class RelayTests(unittest.TestCase):
    def test_two_games_share_the_host_scene(self) -> None:
        relay = Relay()
        server = serve(relay, "127.0.0.1", 0)
        port = int(server.server_address[1])
        base = f"http://127.0.0.1:{port}"
        try:
            created = post_json(f"{base}/sessions", {"name": "Игрок 1"})
            joined = post_json(f"{base}/sessions/{created['code']}/join", {"name": "Игрок 2"})
            host = RelayClient(base, str(created["code"]), str(created["token"]))
            guest = RelayClient(base, str(joined["code"]), str(joined["token"]))
            with tempfile.TemporaryDirectory() as left:
                with tempfile.TemporaryDirectory() as right:
                    host_dir, guest_dir = Path(left), Path(right)
                    (host_dir / "outbox.txt").write_text("1\tscene\tdrugstore\n2\tpose\t1,2,3,0,0,0\n", encoding="utf-8")
                    host_cursor = step(host_dir, host, {"seq": 0, "inbox": ""})
                    guest_cursor = step(guest_dir, guest, {"seq": 0, "inbox": ""})
                    step(guest_dir, guest, guest_cursor)
                    guest_inbox = (guest_dir / "inbox.txt").read_text("utf-8")
                    self.assertIn("scene=drugstore", guest_inbox)
                    self.assertIn("pose=1,2,3,0,0,0", guest_inbox)
                    self.assertIn("Игрок 1 управляет", guest_inbox)
                    (host_dir / "outbox.txt").write_text("1\tscene\tdrugstore\n2\tpose\t1,2,3,0,0,0\n3\topen\td1\ta\tb\n", encoding="utf-8")
                    (guest_dir / "outbox.txt").write_text("1\topen\td1\ta\tb\n", encoding="utf-8")
                    step(host_dir, host, host_cursor)
                    step(guest_dir, guest, {"seq": 0, "inbox": guest_inbox})
                    step(host_dir, host, host_cursor)
                    host_inbox = (host_dir / "inbox.txt").read_text("utf-8")
                    self.assertIn("status=your_turn", host_inbox)
                    self.assertIn("Сейчас ход игрока 1", host_inbox)
        finally:
            server.shutdown()
            server.server_close()

def _drive_view() -> dict[str, str | int]:
    return {"rev": 1, "slot": 0, "connected": 1, "driver": 1, "your_turn": 0, "lock": 0, "scene": "", "pose": "", "dialog": "", "apply": "", "message": "", "status": "drive"}

class QueueTests(unittest.TestCase):
    def test_failed_send_is_retried(self) -> None:
        class Client:
            def __init__(self) -> None:
                self.scenes = 0
                self.poses: list[str] = []

            def scene(self, scene: str) -> None:
                del scene
                self.scenes += 1
                if self.scenes == 1:
                    raise urllib.error.URLError("down")

            def pose(self, pose: str) -> None:
                self.poses.append(pose)

            def poll(self) -> dict[str, str | int]:
                return _drive_view()

        client = Client()
        with tempfile.TemporaryDirectory() as folder:
            bridge = Path(folder)
            (bridge / "outbox.txt").write_text("1\tscene\tdrugstore\n2\tpose\t1,2,3,0,0,0\n", encoding="utf-8")
            cursor = step(bridge, client, {"seq": 0, "inbox": ""})
            self.assertEqual(cursor["seq"], 0)
            self.assertEqual(client.poses, [])
            cursor = step(bridge, client, cursor)
            self.assertEqual(cursor["seq"], 2)
            self.assertEqual(client.poses, ["1,2,3,0,0,0"])

    def test_refused_event_does_not_block_later_ones(self) -> None:
        class Client:
            def __init__(self) -> None:
                self.scenes: list[str] = []

            def pick(self, dialog: str, choice: str) -> None:
                del dialog, choice
                raise RuntimeError('{"error": "unknown choice"}')

            def scene(self, scene: str) -> None:
                self.scenes.append(scene)

            def poll(self) -> dict[str, str | int]:
                return _drive_view()

        client = Client()
        with tempfile.TemporaryDirectory() as folder:
            bridge = Path(folder)
            (bridge / "outbox.txt").write_text("1\tpick\td1\tb\n2\tscene\tcamp\n", encoding="utf-8")
            cursor = step(bridge, client, {"seq": 0, "inbox": ""})
            self.assertEqual(cursor["seq"], 2)
            self.assertEqual(client.scenes, ["camp"])

if __name__ == "__main__":
    unittest.main()
