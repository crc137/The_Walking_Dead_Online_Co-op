from __future__ import annotations

import secrets

INBOX_KEYS = ("rev", "slot", "connected", "driver", "your_turn", "lock", "scene", "pose", "dialog", "apply", "message", "status")

class SessionError(Exception):
    """A move the session refuses."""

class Session:
    def __init__(self, timeout: float = 8.0) -> None:
        self.timeout = timeout
        self.players: list[dict[str, str | int]] = []
        self.seen: dict[str, float] = {}
        self.driver = 0
        self.scene = ""
        self.pose = ""
        self.reports: dict[str, tuple[str, tuple[str, ...]]] = {}
        self.pick: dict[str, str | int] | None = None
        self.rev = 0

    def join(self, name: str, now: float) -> dict[str, str | int]:
        cleaned = " ".join(name.split())
        if not cleaned:
            raise SessionError("name required")
        if len(self.players) >= 2:
            raise SessionError("session full")
        player_id = secrets.token_hex(8)
        slot = len(self.players)
        self.players.append({"id": player_id, "name": cleaned, "slot": slot})
        self.seen[player_id] = now
        self.rev += 1
        return {"player_id": player_id, "slot": slot, "token": player_id}

    def heartbeat(self, token: str, now: float) -> dict[str, str | int]:
        player = self._player(token)
        self.seen[str(player["id"])] = now
        return self.view(token, now)

    def set_scene(self, token: str, scene: str, now: float) -> dict[str, str | int]:
        player = self._player(token)
        self.seen[str(player["id"])] = now
        if player["slot"] == self.driver and scene and scene != self.scene:
            self.scene = scene
            self.rev += 1
        return self.view(token, now)

    def set_pose(self, token: str, pose: str, now: float) -> dict[str, str | int]:
        player = self._player(token)
        self.seen[str(player["id"])] = now
        if player["slot"] == self.driver and pose and pose != self.pose:
            self.pose = pose
            self.rev += 1
        return self.view(token, now)

    def report(self, token: str, dialog: str, choices: list[str], now: float) -> dict[str, str | int]:
        player = self._player(token)
        player_id = str(player["id"])
        self.seen[player_id] = now
        reported = (str(dialog), tuple(str(item) for item in choices))
        if self.reports.get(player_id) != reported:
            self.reports[player_id] = reported
            self._clear_stale_pick()
            self.rev += 1
        return self.view(token, now)

    def pick_choice(self, token: str, dialog: str, choice: str, now: float) -> dict[str, str | int]:
        player = self._player(token)
        self.seen[str(player["id"])] = now
        dialog = str(dialog)
        choice = str(choice)
        if self.pick and self.pick["dialog"] == dialog:
            if self.pick["slot"] == player["slot"]:
                return self.view(token, now)
            raise SessionError("not your turn")
        kind, shared = self._sync(now)
        if kind != "ready" or shared is None or shared[0] != dialog:
            raise SessionError("not ready")
        if choice not in shared[1]:
            raise SessionError("unknown choice")
        if player["slot"] != self.driver:
            raise SessionError("not your turn")
        self.pick = {"dialog": dialog, "choice": choice, "slot": player["slot"]}
        self.driver = 1 - self.driver
        self.rev += 1
        return self.view(token, now)

    def view(self, token: str, now: float) -> dict[str, str | int]:
        player = self._player(token)
        self._clear_stale_pick()
        mine = self.reports.get(str(player["id"]))
        held = self._held_pick(player, mine)
        if held is not None:
            return held
        both = self._both_live(now)
        kind, shared = self._sync(now)
        dialog = shared[0] if shared is not None else (mine[0] if mine else "")
        driving = player["slot"] == self.driver
        your_turn = False
        lock = False
        status = "solo"
        message = ""
        if not both:
            status = "drive" if driving else "solo"
        elif kind == "wait":
            lock = True
            status = "wait"
            message = self._turn_message()
        elif kind == "desync":
            lock = True
            status = "desync"
            message = "Игры разошлись"
        elif kind == "pass":
            status = "drive" if driving else "follow"
            lock = not driving
            if lock:
                message = self._control_message()
        elif kind == "ready":
            your_turn = driving
            lock = not driving
            status = "your_turn" if driving else "their_turn"
            message = self._turn_message()
        elif driving:
            status = "drive"
        else:
            status = "follow"
            lock = True
            message = self._control_message()
        return self._row(player, both, driving, your_turn, lock, dialog, "", message, status)

    def _row(self, player: dict[str, str | int], both: bool, driving: bool, your_turn: bool, lock: bool, dialog: str, apply: str, message: str, status: str) -> dict[str, str | int]:
        return {"rev": self.rev, "slot": player["slot"], "connected": 1 if both else 0, "driver": 1 if driving else 0, "your_turn": 1 if your_turn else 0, "lock": 1 if lock else 0, "scene": self.scene, "pose": "" if driving else self.pose, "dialog": dialog, "apply": apply, "message": message, "status": status}

    def _turn_message(self) -> str:
        return f"Сейчас ход игрока {self.driver + 1}"

    def _control_message(self) -> str:
        return f"Игрок {self.driver + 1} управляет"

    def _player(self, token: str) -> dict[str, str | int]:
        for player in self.players:
            if player["id"] == token:
                return player
        raise SessionError("unknown player")

    def _both_live(self, now: float) -> bool:
        if len(self.players) < 2:
            return False
        return all(now - self.seen[str(player["id"])] <= self.timeout for player in self.players)

    def _sync(self, now: float) -> tuple[str, tuple[str, tuple[str, ...]] | None]:
        if not self._both_live(now):
            return "solo", None
        reports = [self.reports.get(str(player["id"])) for player in self.players]
        if all(report is None for report in reports):
            return "free", None
        if any(report is None for report in reports):
            return "wait", None
        first, second = reports[0], reports[1]
        assert first is not None and second is not None
        if first != second:
            if self._ahead_of_pick(first, second):
                return "wait", None
            return "desync", None
        if len(first[1]) < 2:
            return "pass", first
        return "ready", first

    def _held_pick(self, player: dict[str, str | int], mine: tuple[str, tuple[str, ...]] | None) -> dict[str, str | int] | None:
        if self.pick is None or mine is None:
            return None
        if mine[0] != self.pick["dialog"]:
            return None
        waiting = self.pick["slot"] != player["slot"]
        both = len(self.players) >= 2
        who = int(self.pick["slot"]) + 1
        return self._row(player, both, player["slot"] == self.driver, False, waiting, mine[0], str(self.pick["choice"]) if waiting else "", f"Сейчас ход игрока {who}", "apply" if waiting else "sent")

    def _ahead_of_pick(self, first: tuple[str, tuple[str, ...]], second: tuple[str, tuple[str, ...]]) -> bool:
        if self.pick is None:
            return False
        dialog = self.pick["dialog"]
        return (first[0] == dialog) != (second[0] == dialog)

    def _clear_stale_pick(self) -> None:
        if self.pick is None or len(self.reports) < 2:
            return
        dialog = self.pick["dialog"]
        moved = all(report[0] != dialog for report in self.reports.values())
        if moved:
            self.pick = None

def render_inbox(view: dict[str, str | int]) -> str:
    lines = []
    for key in INBOX_KEYS:
        value = str(view[key]).replace("\n", " ").replace("\r", " ")
        lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"

def parse_outbox(text: str) -> list[dict[str, str | int | list[str]]]:
    events: list[dict[str, str | int | list[str]]] = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 3 or not parts[0].isdigit():
            continue
        kind, payload = parts[1], parts[2]
        if kind == "scene":
            events.append({"seq": int(parts[0]), "kind": "scene", "scene": payload})
        elif kind == "pose":
            events.append({"seq": int(parts[0]), "kind": "pose", "pose": payload})
        elif kind == "open":
            events.append({"seq": int(parts[0]), "kind": "open", "dialog": payload, "choices": parts[3:]})
        elif kind == "pick" and len(parts) >= 4:
            events.append({"seq": int(parts[0]), "kind": "pick", "dialog": payload, "choice": parts[3]})
    return events
