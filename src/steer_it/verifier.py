import errno
import fcntl
import hashlib
import json
import os
import select
import secrets
import shutil
import socket
import socketserver
import stat
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import BinaryIO

from steer_it import beside, migration

MAX_WAIT = 600
CHECK_TIMEOUT = 10
START_WAIT = 10
REQUEST_LIMIT = 64 << 10
OPEN_LIMIT = 32
LINE_LIMIT = OPEN_LIMIT * REQUEST_LIMIT * 8
READ_TIMEOUT = 10
CONNECTION_LIMIT = 64
CHECKS_AT_ONCE = 2
FAILED_LIMIT = 5
FIELDS = ("session_id", "tool_name", "tool_input", "cwd")
OPENSSL_PATH = "/usr/bin:/bin"
LOG_LIMIT = 1 << 20
PORT_TAKEN, LISTENS = 3, "0A"
PROCESSES = Path("/proc")
PEER = struct.Struct("iII")
NO_ADDRESS = "the page of the STEER-IT server"


def request_hash(request: dict) -> str:
    canonical = json.dumps(hashed_fields(request), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def hashed_fields(request: dict) -> dict:
    return {key: request.get(key) for key in FIELDS}


def message(hashed: str, nonce: str) -> bytes:
    return f"steer-it-verifier:{hashed}:{nonce}".encode("ascii")


def folder() -> Path:
    second = beside.name()
    named = None if second else os.environ.get("STEER_IT_VERIFIER_DIR", os.environ.get("STEERLY_VERIFIER_DIR"))
    if not named and not os.environ.get("XDG_RUNTIME_DIR"):
        raise FileNotFoundError("XDG_RUNTIME_DIR is not set. Your login sets it to a private folder of your user, such as /run/user/1000. Start STEER-IT from a normal login terminal")
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
    place = beside.own(runtime / "steer-it") / "verifier" if second else Path(named) if named else migration.verifier_folder(runtime)
    if not place.is_absolute():
        raise PermissionError("the verifier folder must be an absolute path")
    for above in beside.steps(place.parent) if second else []:
        above.mkdir(mode=0o700, exist_ok=True)
    place.mkdir(mode=0o700, exist_ok=True)
    about = place.lstat()
    if not stat.S_ISDIR(about.st_mode) or about.st_uid != os.getuid() or about.st_mode & 0o077:
        raise PermissionError("the verifier folder must be a folder of this user with mode 0700")
    return place


def peer_uid(connection: socket.socket) -> int:
    _, uid, _ = PEER.unpack(connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, PEER.size))
    return uid


def _call(payload: dict, timeout: float) -> list[dict]:
    return exchange(folder() / "socket", payload, timeout)


def exchange(path: Path, payload: dict, timeout: float, server_uid: int | None = None) -> list[dict]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        connection.connect(str(path))
        if server_uid is not None and peer_uid(connection) != server_uid:
            raise PermissionError("the STEER-IT server does not run as the expected user")
        connection.sendall(json.dumps(payload).encode("utf-8") + b"\n")
        with connection.makefile("rb") as lines:
            return [json.loads(line) for line in iter(lambda: lines.readline(LINE_LIMIT), b"")]


def ask(request: dict, timeout: float) -> str:
    try:
        replies = _call({"op": "ask", "request": request, "timeout": timeout}, min(float(timeout), MAX_WAIT) + 5)
    except Exception:
        return "deny"
    return "allow" if replies and replies[-1] == {"decision": "allow"} else "deny"


def page_address() -> str:
    try:
        return (folder() / "page").read_text(encoding="utf-8").strip() + "/"
    except (OSError, KeyError, ValueError):
        return NO_ADDRESS


def open_calls(timeout: float) -> list[dict] | None:
    try:
        replies = _call({"op": "pending"}, timeout)
    except (ConnectionRefusedError, FileNotFoundError, KeyError):
        return []
    except (OSError, ValueError):
        return None
    found = replies[0].get("pending") if replies and isinstance(replies[0], dict) else None
    return found if isinstance(found, list) else None


def pending() -> list[dict]:
    return open_calls(5) or []


def _alive() -> bool:
    try:
        return _call({"op": "ping"}, 2) == [{"ok": True}]
    except (OSError, KeyError, ValueError):
        return False


def _in_memory(content: bytes) -> BinaryIO:
    held = os.fdopen(os.memfd_create("steer-it"), "w+b")
    held.write(content)
    held.flush()
    return held


def verified_by_pem(signed_data: bytes, signature: bytes, public: list[bytes]) -> bool | None:
    openssl = shutil.which("openssl", path=OPENSSL_PATH)
    if openssl is None or not signature or len(signature) > 1024:
        return None
    try:
        for text in public:
            with _in_memory(signature) as sign, _in_memory(text) as key, _in_memory(signed_data) as data:
                checked = subprocess.run(
                    [openssl, "dgst", "-sha256", "-verify", f"/proc/self/fd/{key.fileno()}", "-signature", f"/proc/self/fd/{sign.fileno()}", f"/proc/self/fd/{data.fileno()}"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=CHECK_TIMEOUT,
                    check=False,
                    env={"PATH": OPENSSL_PATH},
                    pass_fds=(key.fileno(), sign.fileno(), data.fileno()),
                )
            if checked.returncode == 0 and checked.stdout.strip() == b"Verified OK":
                return True
    except (OSError, subprocess.SubprocessError):
        return None
    return False


class Book:
    def __init__(self, *, origin: str | None = None, rp_id: str | None = None, store: Path | None = None):
        self.origin = origin
        self.rp_id = rp_id
        self.store = store
        self.open: dict[str, dict] = {}
        self.changed = threading.Condition()
        self.checks = threading.BoundedSemaphore(CHECKS_AT_ONCE)

    def ask(self, request: dict, timeout: float, gone=lambda: False) -> str:
        entry = {
            "id": secrets.token_hex(8),
            "hash": request_hash(request),
            "nonce": secrets.token_hex(16),
            "request": hashed_fields(request),
            "asked_at": time.time(),
            "decision": None,
            "failed": 0,
            "checking": 0,
        }
        deadline = time.monotonic() + max(0.0, min(float(timeout), MAX_WAIT))
        with self.changed:
            if len(self.open) >= OPEN_LIMIT:
                return "deny"
            self.open[entry["id"]] = entry
            while entry["decision"] is None and (left := deadline - time.monotonic()) > 0 and not gone():
                self.changed.wait(min(left, 0.5))
            self.open.pop(entry["id"], None)
            return "allow" if entry["decision"] == "allow" else "deny"

    def listed(self) -> list[dict]:
        with self.changed:
            return [{key: entry[key] for key in ("id", "hash", "nonce", "request", "asked_at")} for entry in self.open.values()]

    def answer_assertion(self, request_id: str, assertion: object) -> bool:
        from steer_it import passkeys, webauthn

        if not self.origin or not self.rp_id or self.store is None or not isinstance(assertion, dict):
            return False
        key = passkeys.key_for(self.store, assertion.get("id"))
        if key is None:
            return False
        origin, rp_id = self.origin, self.rp_id
        return self._answer(request_id, lambda hashed, nonce: webauthn.verdict(assertion, webauthn.challenge(hashed, nonce), key, origin, rp_id))

    def entry(self, request_id: object) -> dict | None:
        return next((entry for entry in self.listed() if entry["id"] == request_id), None)

    def _answer(self, request_id: str, check) -> bool:
        if not isinstance(request_id, str):
            return False
        with self.changed:
            entry = self.open.get(request_id)
            if entry is None or entry["decision"] is not None or entry["failed"] + entry["checking"] >= FAILED_LIMIT:
                return False
            hashed, nonce = entry["hash"], entry["nonce"]
            entry["checking"] += 1
        good = None
        try:
            if self.checks.acquire(timeout=CHECK_TIMEOUT):
                try:
                    good = check(hashed, nonce)
                finally:
                    self.checks.release()
        finally:
            with self.changed:
                entry["checking"] -= 1
                if good is False:
                    entry["failed"] += 1
        if good is not True:
            return False
        with self.changed:
            if self.open.get(request_id) is not entry or entry["decision"] is not None:
                return False
            entry["decision"] = "allow"
            self.open.pop(request_id, None)
            self.changed.notify_all()
            return True


class Handler(socketserver.StreamRequestHandler):
    server: "Server"
    timeout = READ_TIMEOUT

    def handle(self) -> None:
        try:
            if peer_uid(self.connection) != self.server.served:
                return
        except OSError:
            return
        try:
            line = self._line()
            asked = json.loads(line) if line is not None else {}
            reply = json.dumps(self._reply(asked if isinstance(asked, dict) else {}), ensure_ascii=False)
        except Exception:
            reply = json.dumps({"decision": "deny", "ok": False})
        try:
            self.wfile.write(reply.encode("utf-8") + b"\n")
        except OSError:
            return

    def _line(self) -> bytes | None:
        deadline = time.monotonic() + READ_TIMEOUT
        line = b""
        while not line.endswith(b"\n"):
            left = deadline - time.monotonic()
            if left <= 0 or len(line) > REQUEST_LIMIT:
                return None
            self.connection.settimeout(left)
            part = self.connection.recv(REQUEST_LIMIT + 1 - len(line))
            if not part:
                break
            line += part
        return line if len(line) <= REQUEST_LIMIT else None

    def _gone(self) -> bool:
        try:
            ready, _, _ = select.select([self.connection], [], [], 0)
            return bool(ready) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def _reply(self, asked: dict) -> dict:
        book = self.server.book
        match asked.get("op"):
            case "ping":
                return {"ok": True}
            case "ask" if isinstance(asked.get("request"), dict) and isinstance(asked.get("timeout"), (int, float)):
                return {"decision": book.ask(asked["request"], asked["timeout"], self._gone)}
            case "pending":
                return {"pending": book.listed()}
            case "stop":
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return {"ok": True}
        return {"decision": "deny", "ok": False}


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path: Path, book: Book, served: int | None = None):
        self.book = book
        self.served = os.getuid() if served is None else served
        self.slots = threading.BoundedSemaphore(CONNECTION_LIMIT)
        super().__init__(str(path), Handler)

    def process_request(self, request, client_address) -> None:
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def serve() -> int:
    place = folder()
    with (place / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("a STEER-IT server runs already", file=sys.stderr)
            return 1
        from steer_it import page

        book = Book()
        try:
            port = page.configured_port()
            shown = page.Page(book, port)
        except (OSError, ValueError) as error:
            print(f"STEER-IT server cannot serve the page: {error}", file=sys.stderr)
            return PORT_TAKEN if isinstance(error, OSError) and error.errno == errno.EADDRINUSE else 1
        book.origin, book.rp_id, book.store = shown.origin, page.RP_ID, shown.store
        (place / "page").write_text(shown.origin + "\n")
        threading.Thread(target=shown.serve_forever, daemon=True).start()
        path = place / "socket"
        path.unlink(missing_ok=True)
        old = os.umask(0o077)
        try:
            server = Server(path, book)
        finally:
            os.umask(old)
        try:
            server.serve_forever()
        finally:
            server.server_close()
            shown.shutdown()
            shown.server_close()
            path.unlink(missing_ok=True)
            (place / "page").unlink(missing_ok=True)
    return 0


def start() -> int:
    try:
        place = folder()
    except (OSError, KeyError) as error:
        print(f"STEER-IT server cannot use its folder: {error}", file=sys.stderr)
        return 1
    if _alive():
        print("a STEER-IT server runs already", file=sys.stderr)
        return 1
    _trim(place / "server.log")
    try:
        log = os.fdopen(os.open(place / "server.log", os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600), "ab")
    except OSError as error:
        print(f"STEER-IT server cannot open its log {place / 'server.log'}: {error.strerror or error}", file=sys.stderr)
        return 1
    with log:
        process = subprocess.Popen(
            [sys.executable, "-P", "-m", "steer_it", "server", "serve"],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
            cwd=place,
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parent.parent)},
        )
    deadline = time.monotonic() + START_WAIT
    while time.monotonic() < deadline:
        if _alive():
            print("STEER-IT server started")
            return 0
        code = process.poll()
        if code == PORT_TAKEN:
            port = _port()
            print(f"a STEER-IT server runs already on port {port}" if _own_server(port) else f"STEER-IT server: port {port} is taken. Stop that program, then run steer server start", file=sys.stderr)
            return 1
        if code is not None:
            print(f"STEER-IT server stopped at start; see {place / 'server.log'}", file=sys.stderr)
            return 1
        time.sleep(0.05)
    print(f"STEER-IT server did not answer within 10 s; see {place / 'server.log'}", file=sys.stderr)
    return 1


def _port() -> int:
    from steer_it import page

    return page.configured_port()


def _own_server(port: int) -> bool:
    sockets = set()
    for table in ("tcp", "tcp6"):
        try:
            lines = (PROCESSES / "net" / table).read_text(encoding="utf-8").splitlines()[1:]
        except OSError:
            continue
        fields = [line.split() for line in lines]
        sockets |= {f"socket:[{field[9]}]" for field in fields if field[1].endswith(f":{port:04X}") and field[3] == LISTENS and field[7] == str(os.getuid())}
    return bool(sockets) and any(_serves(process, sockets) for process in PROCESSES.iterdir() if process.name.isdigit())


def _serves(process: Path, sockets: set[str]) -> bool:
    try:
        words = (process / "cmdline").read_bytes().split(b"\0")
        if [b"steer_it", b"server", b"serve"] != words[-4:-1]:
            return False
        return any(os.readlink(held) in sockets for held in (process / "fd").iterdir())
    except OSError:
        return False


def _trim(log: Path) -> None:
    try:
        about = log.lstat()
        if stat.S_ISLNK(about.st_mode) or about.st_size > LOG_LIMIT:
            log.replace(log.with_name(log.name + ".1"))
    except OSError:
        return


def stop() -> int:
    if not _alive():
        print("no STEER-IT server runs")
        return 0
    try:
        _call({"op": "stop"}, 5)
    except (OSError, KeyError, ValueError):
        pass
    deadline = time.monotonic() + START_WAIT
    while time.monotonic() < deadline:
        if not (folder() / "socket").exists():
            print("STEER-IT server stopped")
            return 0
        time.sleep(0.05)
    print("STEER-IT server did not stop within 10 s", file=sys.stderr)
    return 1


def status() -> int:
    if _alive():
        print("STEER-IT server runs")
        return 0
    print("no STEER-IT server runs")
    return 1


def run_serve() -> int:
    try:
        return serve()
    except (OSError, KeyError) as error:
        print(f"STEER-IT server stopped: {error}", file=sys.stderr)
        return 1
