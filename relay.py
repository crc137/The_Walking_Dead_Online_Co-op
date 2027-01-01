from __future__ import annotations

import json
import secrets
import string
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from server.sync import Session, SessionError

_ALPHABET = string.ascii_uppercase + string.digits

def _code(existing: dict[str, Session]) -> str:
    while True:
        value = "".join(secrets.choice(_ALPHABET) for _ in range(4))
        if value not in existing:
            return value

class Relay:
    def __init__(self, timeout: float = 8.0) -> None:
        self.timeout = timeout
        self.sessions: dict[str, Session] = {}
        self.lock = threading.Lock()

    def create(self, name: str) -> dict[str, Any]:
        with self.lock:
            code = _code(self.sessions)
            session = Session(timeout=self.timeout)
            joined = session.join(name, time.monotonic())
            self.sessions[code] = session
        joined["code"] = code
        return joined

    def join(self, code: str, name: str) -> dict[str, Any]:
        with self.lock:
            joined = self._session(code).join(name, time.monotonic())
        joined["code"] = code.upper()
        return joined

    def heartbeat(self, code: str, token: str) -> dict[str, Any]:
        return self._call(code,lambda session: session.heartbeat(token, time.monotonic()))

    def scene(self, code: str, token: str, scene: str) -> dict[str, Any]:
        return self._call(code,lambda session: session.set_scene(token, scene, time.monotonic()))

    def pose(self, code: str, token: str, pose: str) -> dict[str, Any]:
        return self._call(code,lambda session: session.set_pose(token, pose, time.monotonic()))

    def report(self,code: str,token: str,dialog: str,choices: list[str]) -> dict[str, Any]:
        return self._call(code,lambda session: session.report(token, dialog, choices, time.monotonic()))

    def pick(self, code: str, token: str, dialog: str, choice: str) -> dict[str, Any]:
        return self._call(code,lambda session: session.pick_choice(token, dialog, choice, time.monotonic()))

    def _call(self, code: str, action: Any) -> dict[str, Any]:
        with self.lock:
            return action(self._session(code))

    def _session(self, code: str) -> Session:
        session = self.sessions.get(code.upper())
        if session is None:
            raise SessionError("unknown session")
        return session

def _read_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0"))
    raw = handler.rfile.read(length) if length else b"{}"
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise SessionError("expected an object")
    return data

def _send(handler: BaseHTTPRequestHandler, status: int, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)

def make_handler(relay: Relay) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            path = unquote(urlparse(self.path).path).strip("/")
            parts = path.split("/")
            try:
                result = self._route(parts, _read_json(self))
            except SessionError as exc:
                _send(self, 400, {"error": str(exc)})
                return
            except (json.JSONDecodeError, ValueError):
                _send(self, 400, {"error": "bad request"})
                return
            _send(self, 200, result)

        def _route(self, parts: list[str], payload: dict[str, Any]) -> dict[str, Any]:
            if parts == ["sessions"]:
                return relay.create(str(payload.get("name", "")))
            if len(parts) == 3 and parts[0] == "sessions":
                code, action = parts[1], parts[2]
                token = str(payload.get("token", ""))
                if action == "join":
                    return relay.join(code, str(payload.get("name", "")))
                if action == "poll":
                    return relay.heartbeat(code, token)
                if action == "scene":
                    return relay.scene(code, token, str(payload.get("scene", "")))
                if action == "pose":
                    return relay.pose(code, token, str(payload.get("pose", "")))
                if action == "open":
                    choices = payload.get("choices", [])
                    if not isinstance(choices, list):
                        raise SessionError("choices must be a list")
                    return relay.report(code,token,str(payload.get("dialog", "")),[str(item) for item in choices])
                if action == "pick":
                    return relay.pick(code,token,str(payload.get("dialog", "")),str(payload.get("choice", "")))
            raise SessionError("unknown route")

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    return Handler

def serve(relay: Relay, host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(relay))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server
