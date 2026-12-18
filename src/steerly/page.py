import html
import http.server
import json
import os
import secrets
import sys
import threading
import time
import tomllib
from pathlib import Path

from steerly import passkeys, webauthn

DEFAULT_PORT = 8799
HOST = "127.0.0.1"
RP_ID = "localhost"
BODY_LIMIT = 64 << 10
CHALLENGE_SECONDS = 180
CHALLENGE_LIMIT = 16
CONNECTION_LIMIT = 32
POLICY = "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
STYLE = b"body{font:16px system-ui,sans-serif;max-width:48em;margin:1em auto;padding:0 1em}pre{background:#eee;padding:.75em;white-space:pre-wrap;overflow-wrap:anywhere}ol{list-style:none;padding:0}li{margin-bottom:1.5em}li:target{outline:3px solid #06c;outline-offset:.5em}\n"


def config_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "steerly" / "config.toml"


def configured_port() -> int:
    path = config_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return DEFAULT_PORT
    section = tomllib.loads(text).get("page", {})
    port = section.get("port", DEFAULT_PORT) if isinstance(section, dict) else None
    if not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535:
        raise ValueError(f"{path}: [page] port must be a whole number from 0 to 65535")
    return port


class Page(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, book, port: int, store: Path | None = None):
        self.book = book
        self.store = store if store is not None else passkeys.folder()
        self.challenges: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(CONNECTION_LIMIT)
        super().__init__((HOST, port), Handler)
        self.port = self.server_address[1]
        self.origin = f"http://localhost:{self.port}"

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

    def issue(self) -> dict:
        now = time.monotonic()
        with self.lock:
            for token in [token for token, state in self.challenges.items() if state["expires"] < now]:
                del self.challenges[token]
            if len(self.challenges) >= CHALLENGE_LIMIT:
                raise passkeys.Refused("too many registrations wait; try again in a few minutes")
            known = passkeys.checked_store(self.store)
            state = {"create": secrets.token_bytes(32), "authorize": secrets.token_bytes(32) if known else None, "expires": now + CHALLENGE_SECONDS}
            token = webauthn.encode(state["create"])
            self.challenges[token] = state
        return {
            "challenge": token,
            "rp_id": RP_ID,
            "user": webauthn.encode(secrets.token_bytes(16)),
            "stored": [entry["id"] for entry in known],
            "authorize": webauthn.encode(state["authorize"]) if state["authorize"] else None,
        }

    def register(self, asked: dict) -> dict:
        with self.lock:
            state = self.challenges.pop(asked.get("challenge"), None) if isinstance(asked.get("challenge"), str) else None
        if state is None or state["expires"] < time.monotonic():
            raise passkeys.Refused("the registration challenge is unknown or expired; start again")
        authorization = asked.get("authorization")
        key = passkeys.key_for(self.store, authorization.get("id")) if isinstance(authorization, dict) else None
        authorized = state["authorize"] is not None and key is not None and webauthn.checked_with(authorization, state["authorize"], key, self.origin, RP_ID)
        entry = passkeys.registered(asked.get("registration"), state["create"], self.origin, RP_ID)
        with self.lock:
            if passkeys.checked_store(self.store) and not authorized:
                raise passkeys.Refused("a new passkey needs an answer from a registered passkey first")
            if not passkeys.checked_store(self.store) and state["authorize"] is not None:
                raise passkeys.Refused("the stored passkeys changed during the registration; start again")
            passkeys.store(self.store, entry)
        return {"ok": True, "id": entry["id"], "attachment": entry["attachment"], "transports": entry["transports"]}


class Handler(http.server.BaseHTTPRequestHandler):
    server: Page
    timeout = 10

    def do_GET(self) -> None:
        if self.headers.get("Host") != f"localhost:{self.server.port}":
            return self._send(403, "text/plain; charset=utf-8", b"steer-it page: open it at " + self.server.origin.encode() + b"\n")
        match self.path:
            case "/":
                return self._send(200, "text/html; charset=utf-8", render(self.server.book.listed()).encode("utf-8"))
            case "/pending":
                return self._send(200, "application/json", json.dumps(self.server.book.listed(), ensure_ascii=False).encode("utf-8"))
            case "/page.css":
                return self._send(200, "text/css; charset=utf-8", STYLE)
            case "/register":
                return self._send(200, "text/html; charset=utf-8", render_register(len(passkeys.stored(self.server.store))).encode("utf-8"))
            case "/register.js":
                return self._send(200, "text/javascript; charset=utf-8", REGISTER_SCRIPT)
            case "/page.js":
                return self._send(200, "text/javascript; charset=utf-8", PAGE_SCRIPT)
        self._send(404, "text/plain; charset=utf-8", b"not found\n")

    def do_POST(self) -> None:
        if self.headers.get("Host") != f"localhost:{self.server.port}" or self.headers.get("Origin") != self.server.origin:
            return self._json(403, {"ok": False, "error": f"open the page at {self.server.origin}"})
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            return self._json(411, {"ok": False, "error": "the request needs a Content-Length"})
        if not 0 <= length <= BODY_LIMIT or self.headers.get_content_type() != "application/json":
            return self._json(400, {"ok": False, "error": "the request must be JSON of at most 64 KiB"})
        try:
            asked = json.loads(self.rfile.read(length))
        except (ValueError, RecursionError, OSError):
            asked = None
        if not isinstance(asked, dict):
            return self._json(400, {"ok": False, "error": "the request must be a JSON object"})
        try:
            match self.path:
                case "/register/options":
                    return self._json(200, self.server.issue())
                case "/register":
                    return self._json(200, self.server.register(asked))
                case "/answer/options":
                    return self._answer_options(asked)
                case "/answer":
                    allowed = self.server.book.answer_assertion(asked.get("id"), asked.get("assertion"))
                    return self._json(200 if allowed else 400, {"ok": True} if allowed else {"ok": False, "error": "refused: this passkey answer does not fit the call; the call stays open"})
        except passkeys.Refused as refused:
            return self._json(400, {"ok": False, "error": str(refused)})
        except Exception as error:
            print(f"steer-it page: {self.path} failed: {type(error).__name__}: {error}", file=sys.stderr, flush=True)
            return self._json(500, {"ok": False, "error": "the STEER-IT server failed; see server.log"})
        self._json(404, {"ok": False, "error": "not found"})

    def _answer_options(self, asked: dict) -> None:
        entry = self.server.book.entry(asked.get("id"))
        if entry is None:
            return self._json(404, {"ok": False, "error": "no open call has this id"})
        known = passkeys.checked_store(self.server.store)
        if not known:
            return self._json(400, {"ok": False, "error": "no passkey is registered; register one at /register"})
        return self._json(200, {
            "challenge": webauthn.encode(webauthn.challenge(entry["hash"], entry["nonce"])),
            "rp_id": RP_ID,
            "allow": [stored["id"] for stored in known],
        })

    def _json(self, status: int, data: dict) -> None:
        self._send(status, "application/json", json.dumps(data).encode("utf-8"))

    def _send(self, status: int, kind: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", POLICY)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        return


def anchor(request_id: object) -> str:
    return f"call-{request_id}"


def render(entries: list[dict]) -> str:
    items = []
    for entry in entries:
        request = entry.get("request") or {}
        asked = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(entry.get("asked_at") or 0))
        shown = json.dumps(request.get("tool_input"), indent=2, ensure_ascii=False)
        items.append(
            f"<li id=\"{_text(anchor(entry.get('id')))}\"><p>Tool <b>{_text(request.get('tool_name'))}</b> in session {_text(request.get('session_id'))}, "
            f"folder {_text(request.get('cwd'))}, asked {_text(asked)}</p><pre>{_text(shown)}</pre>"
            f"<p>Request {_text(entry.get('id'))}</p>"
            f"<p><button class=\"allow\" data-id=\"{_text(entry.get('id'))}\">Allow with passkey</button></p><pre class=\"result\"></pre></li>"
        )
    listing = f"<ol>{''.join(items)}</ol>" if items else "<p>No call waits for an answer.</p>"
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>STEER-IT: open tool calls</title><link rel="stylesheet" href="/page.css"></head><body>'
        f"<h1>Open tool calls</h1>{listing}<p><a href=\"/\">Reload</a> · <a href=\"/register\">Passkeys</a></p>"
        '<script src="/page.js"></script></body></html>'
    )


def render_register(count: int) -> str:
    state = f"{count} passkey{'s' if count != 1 else ''} registered." if count else "No passkey is registered. The first registration needs no other passkey."
    later = "<p>A new passkey needs an answer from a registered passkey first.</p>" if count else ""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>STEER-IT: passkeys</title><link rel="stylesheet" href="/page.css"></head><body>'
        f"<h1>Passkeys</h1><p>{_text(state)}</p>{later}"
        '<p><button id="register">Register a passkey</button></p><pre id="result"></pre>'
        '<p><a href="/">Open tool calls</a></p><script src="/register.js"></script></body></html>'
    )


REGISTER_SCRIPT = b"""const b64 = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/, "");
const unb64 = (text) => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const show = (text) => { document.getElementById("result").textContent = text; };
const post = (path, data) => fetch(path, {method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify(data)}).then((answer) => answer.json());
document.getElementById("register").addEventListener("click", async () => {
  try {
    const options = await post("/register/options", {});
    if (options.ok === false) { show(options.error); return; }
    const known = options.stored.map((id) => ({type: "public-key", id: unb64(id)}));
    let authorization = null;
    if (options.authorize) {
      show("Answer with a registered passkey first.");
      const given = await navigator.credentials.get({publicKey: {challenge: unb64(options.authorize), rpId: options.rp_id, allowCredentials: known, userVerification: "required", timeout: 120000}});
      authorization = {id: given.id, authenticatorData: b64(given.response.authenticatorData), clientDataJSON: b64(given.response.clientDataJSON), signature: b64(given.response.signature)};
    }
    show("Create the new passkey.");
    const made = await navigator.credentials.create({publicKey: {
      challenge: unb64(options.challenge), rp: {id: options.rp_id, name: "steerly"},
      user: {id: unb64(options.user), name: "steerly", displayName: "steerly"},
      pubKeyCredParams: [{type: "public-key", alg: -7}], excludeCredentials: known, attestation: "none",
      authenticatorSelection: {userVerification: "required", residentKey: "preferred"}, timeout: 120000}});
    const response = made.response;
    const registration = {id: made.id, clientDataJSON: b64(response.clientDataJSON), authenticatorData: b64(response.getAuthenticatorData()),
      publicKey: b64(response.getPublicKey()), publicKeyAlgorithm: response.getPublicKeyAlgorithm(),
      transports: response.getTransports ? response.getTransports() : [], attachment: made.authenticatorAttachment};
    const result = await post("/register", {challenge: options.challenge, registration, authorization});
    show(result.ok ? "Registered passkey " + result.id + " (" + (result.attachment || "attachment not reported") + ", " + result.transports.join(" ") + ")." : "Refused: " + result.error);
  } catch (error) {
    show("Stopped: " + error.name + ": " + error.message);
  }
});
"""


PAGE_SCRIPT = b"""const b64 = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/, "");
const unb64 = (text) => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const post = (path, data) => fetch(path, {method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify(data)}).then((answer) => answer.json());
for (const button of document.querySelectorAll("button.allow")) {
  const show = (text) => { button.parentElement.nextElementSibling.textContent = text; };
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const id = button.dataset.id;
      const options = await post("/answer/options", {id});
      if (options.ok === false) { show(options.error); button.disabled = false; return; }
      show("Confirm on your passkey device.");
      const given = await navigator.credentials.get({publicKey: {challenge: unb64(options.challenge), rpId: options.rp_id,
        allowCredentials: options.allow.map((known) => ({type: "public-key", id: unb64(known)})), userVerification: "required", timeout: 120000}});
      const assertion = {id: given.id, authenticatorData: b64(given.response.authenticatorData), clientDataJSON: b64(given.response.clientDataJSON), signature: b64(given.response.signature)};
      const result = await post("/answer", {id, assertion});
      show(result.ok ? "Allowed. The call runs now." : result.error);
      if (!result.ok) { button.disabled = false; }
    } catch (error) {
      show("Stopped: " + error.name + ": " + error.message);
      button.disabled = false;
    }
  });
}
"""


def _text(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)
