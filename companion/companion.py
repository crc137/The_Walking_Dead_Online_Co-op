from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from server.sync import parse_outbox, render_inbox

class RelayClient:
    def __init__(self, base: str, code: str, token: str) -> None:
        self.base = base.rstrip("/")
        self.code = code
        self.token = token

    def poll(self) -> dict:
        return self._post("poll", {})

    def scene(self, scene: str) -> dict:
        return self._post("scene", {"scene": scene})

    def pose(self, pose: str) -> dict:
        return self._post("pose", {"pose": pose})

    def open_dialog(self, dialog: str, choices: list[str]) -> dict:
        return self._post("open", {"dialog": dialog, "choices": choices})

    def pick(self, dialog: str, choice: str) -> dict:
        return self._post("pick", {"dialog": dialog, "choice": choice})

    def _post(self, action: str, payload: dict) -> dict:
        body = json.dumps({"token": self.token, **payload}).encode("utf-8")
        url = f"{self.base}/sessions/{self.code}/{action}"
        request = urllib.request.Request(url,data=body,headers={"Content-Type": "application/json"},method="POST")
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(detail or exc.reason) from exc

def post_json(url: str, payload: dict) -> dict:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url,data=body,headers={"Content-Type": "application/json"},method="POST")
    with urllib.request.urlopen(request, timeout=3) as response:
        return json.loads(response.read().decode("utf-8"))

def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)

_PERMANENT = ("not your turn","unknown choice","unknown player","unknown session","unknown route","session full","name required","bad request","choices must be a list","expected an object")

def _note(cursor: dict[str, int | str], text: str) -> None:
    if text == cursor.get("note"):
        return
    cursor["note"] = text
    if text:
        print(f"companion: {text}", file=sys.stderr)

def _permanent(exc: BaseException) -> bool:
    text = str(exc)
    return any(item in text for item in _PERMANENT)

def step(bridge: Path,client: RelayClient,cursor: dict[str, int | str]) -> dict[str, int | str]:
    outbox = bridge / "outbox.txt"
    last = int(cursor.get("seq", 0))
    held = False
    if outbox.exists():
        events = parse_outbox(outbox.read_text(encoding="utf-8"))
        for event in events:
            seq = int(event["seq"])
            if seq <= last:
                continue
            try:
                _send_event(client, event)
            except urllib.error.URLError as exc:
                _note(cursor, f"retry {seq}: {exc}")
                held = True
                break
            except (OSError, RuntimeError) as exc:
                if not _permanent(exc):
                    _note(cursor, f"retry {seq}: {exc}")
                    held = True
                    break
                _note(cursor, f"skip {seq}: {exc}")
            last = seq
    cursor["seq"] = last
    if held:
        return cursor
    try:
        view = client.poll()
    except (OSError, RuntimeError, urllib.error.URLError) as exc:
        _note(cursor, f"retry poll: {exc}")
        return cursor
    inbox = render_inbox(view)
    if inbox != cursor.get("inbox"):
        write_atomic(bridge / "inbox.txt", inbox)
        cursor["inbox"] = inbox
    label = f"{view['status']}|{view['message']}"
    if label != cursor.get("label"):
        cursor["label"] = label
        print(f"{view['status']} {view['message'] or '-'}")
    return cursor

def _send_event(client: RelayClient, event: dict) -> None:
    kind = event["kind"]
    if kind == "scene":
        client.scene(str(event["scene"]))
    elif kind == "pose":
        client.pose(str(event["pose"]))
    elif kind == "open":
        choices = [str(item) for item in event["choices"]]
        client.open_dialog(str(event["dialog"]), choices)
    else:
        client.pick(str(event["dialog"]), str(event["choice"]))

def run(bridge: Path, client: RelayClient) -> None:
    cursor: dict[str, int | str] = {"seq": 0, "inbox": ""}
    while True:
        try:
            step(bridge, client, cursor)
        except (OSError, RuntimeError, urllib.error.URLError) as exc:
            print(f"companion: {exc}", file=sys.stderr)
        time.sleep(0.2)

def main() -> None:
    parser = argparse.ArgumentParser(description="Sync two copies of the game")
    sub = parser.add_subparsers(dest="role", required=True)
    host = sub.add_parser("host")
    host.add_argument("--name", default="Игрок 1")
    host.add_argument("--host", default="0.0.0.0")
    host.add_argument("--port", type=int, default=8775)
    host.add_argument("--bridge", type=Path, required=True)
    join = sub.add_parser("join")
    join.add_argument("--name", default="Игрок 2")
    join.add_argument("--code", required=True)
    join.add_argument("--server", required=True)
    join.add_argument("--bridge", type=Path, required=True)
    args = parser.parse_args()
    if args.role == "host":
        from server.relay import Relay, serve

        relay = Relay()
        server = serve(relay, args.host, args.port)
        port = int(server.server_address[1])
        created = post_json(f"http://127.0.0.1:{port}/sessions", {"name": args.name})
        client = RelayClient(f"http://127.0.0.1:{port}",str(created["code"]),str(created["token"]))
        print(f"code {created['code']}")
        print("friend: python3 companion/companion.py join "f"--server http://<this-ip>:{port} "f"--code {created['code']} ""--bridge <their OnlineCoop folder>")
    else:
        created = post_json(f"{args.server.rstrip('/')}/sessions/{args.code}/join",{"name": args.name})
        client = RelayClient(args.server, str(created["code"]), str(created["token"]))
        print(f"joined {created['code']} as player {int(created['slot']) + 1}")
    run(args.bridge, client)

if __name__ == "__main__":
    main()
