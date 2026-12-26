"""An OpenCode server that a test scripts: real HTTP on this machine, no OpenCode, no model and no network.

It answers the few routes `llm/opencode_cli.py` uses, in the shapes OpenCode 1.4.3 gives (read from a live server
on 2026-12-25), its odd one too: a message for a model it does not have is answered 200 with an empty body.
"""

from __future__ import annotations

import base64
import io
import json
import threading
import time
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

KEY = "sk-the-persons-own-key-000000000000"
TOKENS = {"input": 200, "output": 40, "reasoning": 5, "cache": {"read": 700, "write": 30}}


class FakeTree:
    """What `procutil.spawn_tree` gives back, over a :class:`_Served` instead of a process."""

    def __init__(self, served: _Served | None, says: str = "") -> None:
        self.served = served
        self.killed = False
        self.ends_detached = False
        self.proc = self
        self.stdout = io.BytesIO(says.encode())
        self.pid = 4242

    def poll(self) -> int | None:
        return 1 if self.killed or self.served is None or self.served.down else None

    def kill(self, grace: float = 10.0) -> None:
        self.killed = True
        if self.served is not None:
            self.served.stop()


class FakeOpenCode:
    """Every server a test starts, what they were sent, and the answers they give in turn.

    An answer is a text, or a dict: ``text``, ``error`` (OpenCode's error object), ``parts`` (as they are),
    ``finish``, ``model`` (the id that answered), ``hang`` (never answers), ``retry`` (keeps trying: the provider's message,
    with ``attempt`` and ``wait``, the seconds to the next try), ``loops`` (the model is asked again and again),
    ``before`` (how many times it was asked before this answer), ``dies`` (the server ends).
    """

    def __init__(self) -> None:
        self.answers: list[str | dict[str, Any]] = []
        self.starts: list[dict[str, Any]] = []  # argv, cwd, env, config, files: one per server started
        self.trees: list[FakeTree] = []
        self.messages: list[dict[str, Any]] = []
        self.sessions: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.aborted: list[str] = []
        self.refused = 0  # requests without the password
        # What the person's own OpenCode is set to.
        self.model: str | None = None
        self.mcp: dict[str, Any] = {}
        self.providers = {"opencode": ["big-pickle", "nemo-free"], "azure": ["DeepSeek-V4.1"], "anthropic": ["claude-sonnet-5-5"]}
        self.version = "1.4.3"
        self.broken = ""  # it ends at once and says this
        self.hold = ""  # a path that is not answered while this is set, or "spawn"
        self.reached = threading.Event()  # that point was reached

    def wait_here(self, point: str, over: threading.Event) -> None:
        if self.hold == point:
            self.reached.set()
            while self.hold == point and not over.is_set():
                time.sleep(0.01)

    def spawn(self, argv: list[str], cwd: str | Path, env: Mapping[str, str] | None = None, **_: Any) -> FakeTree:
        env = dict(env or {})
        config = json.loads(env.get("OPENCODE_CONFIG_CONTENT") or "{}")
        self.starts.append({"argv": argv, "cwd": Path(cwd), "env": env, "config": config, "files": list(Path(cwd).iterdir())})
        if self.broken:
            tree = FakeTree(None, self.broken)
        else:
            tree = FakeTree(_Served(self, int(argv[argv.index("--port") + 1]), env.get("OPENCODE_SERVER_PASSWORD", ""), config))
        self.trees.append(tree)
        self.wait_here("spawn", threading.Event())
        return tree

    def told(self, n: int = -1) -> str:
        """The text of a message as the model would read it."""
        return "".join(part["text"] for part in self.messages[n]["parts"])

    def wait_for(self, count: int, what: list[Any], seconds: float = 10.0) -> None:
        until = time.monotonic() + seconds
        while len(what) < count and time.monotonic() < until:
            time.sleep(0.01)
        assert len(what) >= count

    def stop(self) -> None:
        for tree in self.trees:
            tree.kill()


class _Served:
    def __init__(self, fake: FakeOpenCode, port: int, password: str, config: dict[str, Any]) -> None:
        self.fake, self.password, self.config = fake, password, config
        self.down = False
        self.let_go = threading.Event()
        self.waiting: dict[str, dict[str, Any]] = {}  # session id -> what `/session/status` says of it
        self.asked: dict[str, int] = {}  # session id -> how many times the model was asked
        self.looping: set[str] = set()
        self.server = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def stop(self) -> None:
        if not self.down:
            self.down = True
            self.let_go.set()
            self.server.shutdown()
            self.server.server_close()

    def _config(self) -> dict[str, Any]:
        mcp = {name: {**entry, **(self.config.get("mcp") or {}).get(name, {})} for name, entry in self.fake.mcp.items()}
        own = {"model": self.fake.model} if self.fake.model else {}
        return {**own, **self.config, "mcp": mcp}

    def _providers(self) -> dict[str, Any]:
        rows = [
            {"id": name, "name": name.title(), "key": KEY, "options": {"apiKey": KEY}, "models": {model: {"id": model} for model in models}}
            for name, models in self.fake.providers.items()
        ]
        return {"providers": rows, "default": {name: models[0] for name, models in self.fake.providers.items()}}

    def answer(self, session: str, body: dict[str, Any]) -> dict[str, Any] | None:
        asked = body.get("model") or {}
        if asked.get("modelID") not in self.fake.providers.get(asked.get("providerID"), []):
            return None  # 200 and nothing: what 1.4.3 does
        self.fake.messages.append(body)
        given = self.fake.answers.pop(0) if self.fake.answers else "ok"
        reply: dict[str, Any] = {"text": given} if isinstance(given, str) else given
        if reply.get("dies"):
            threading.Thread(target=self.stop, daemon=True).start()
            self.let_go.wait(10)
            return None
        if reply.get("retry"):
            next_try = int((time.time() + reply.get("wait", 0)) * 1000)
            self.waiting[session] = {"type": "retry", "attempt": reply.get("attempt", 3), "message": reply["retry"], "next": next_try}
        if reply.get("loops"):
            self.looping.add(session)
        if reply.get("hang") or reply.get("retry") or reply.get("loops"):
            self.let_go.wait(30)
            return {"info": {"error": {"name": "MessageAbortedError", "data": {"message": "Aborted"}}}, "parts": []}
        info: dict[str, Any] = {
            "role": "assistant", "providerID": asked["providerID"], "modelID": reply.get("model", asked["modelID"]),
            "tokens": TOKENS, "cost": 0, "finish": reply.get("finish", "stop"),
        }  # fmt: skip
        if "error" in reply:
            info["error"] = reply["error"]
        self.asked[session] = 1 + reply.get("before", 0)
        parts = reply.get("parts", [{"type": "step-start"}, {"type": "text", "text": reply.get("text", "")}, {"type": "step-finish"}])
        return {"info": info, "parts": parts}

    def history(self, session: str) -> list[dict[str, Any]]:
        if session in self.looping:
            self.asked[session] = self.asked.get(session, 0) + 2
        answers = [{"info": {"role": "assistant", "tokens": TOKENS}, "parts": []}] * self.asked.get(session, 0)
        return [{"info": {"role": "user"}, "parts": []}, *answers]

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        served, fake = self, self.fake

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send(self, value: Any, status: int = 200) -> None:
                if served.down:  # a process that has ended answers nothing: the connection just closes
                    self.close_connection = True
                    return
                body = b"" if value is None else json.dumps(value).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass  # the caller is gone: that is what some tests are about

            def _handle(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size) or b"{}") if size else {}
                wanted = "Basic " + base64.b64encode(f"opencode:{served.password}".encode()).decode()
                if served.password and self.headers.get("Authorization") != wanted:
                    fake.refused += 1
                    self._send({"error": "unauthorized"}, 401)
                    return
                fake.wait_here(self.path, served.let_go)
                path = self.path.split("?")[0].strip("/").split("/")
                match (self.command, *path):
                    case ("GET", "global", "health"):
                        self._send({"healthy": True, "version": fake.version})
                    case ("GET", "config"):
                        self._send(served._config())
                    case ("GET", "config", "providers"):
                        self._send(served._providers())
                    case ("GET", "session", "status"):
                        self._send(served.waiting)
                    case ("GET", "session", session, "message"):
                        self._send(served.history(session))
                    case ("POST", "session"):
                        fake.sessions.append(body)
                        self._send({"id": f"ses_{len(fake.sessions)}"})
                    case ("POST", "session", session, "message"):
                        self._send(served.answer(session, body))
                    case ("POST", "session", session, "abort"):
                        fake.aborted.append(session)
                        served.let_go.set()
                        served.let_go = threading.Event()
                        self._send(True)
                    case ("DELETE", "session", session):
                        fake.deleted.append(session)
                        self._send(True)
                    case _:
                        self._send({"error": "no such route"}, 404)

            do_GET = do_POST = do_DELETE = _handle  # noqa: N815

        return Handler
