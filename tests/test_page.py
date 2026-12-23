import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import page, verifier

HOSTILE = {"session_id": "s-<i>1</i>", "tool_name": "Bash<b>", "tool_input": {"command": "<script>alert(1)</script>", "note": "a & \"b\" 'c'"}, "cwd": "/work/<img src=x>"}


class PageTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.book = verifier.Book()
        self.page = page.Page(self.book, 0)
        threading.Thread(target=self.page.serve_forever, daemon=True).start()
        self.addCleanup(self.page.server_close)
        self.addCleanup(self.page.shutdown)

    def get(self, path: str, host: str | None = None) -> tuple[int, dict, bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.page.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request("GET", path, headers={"Host": host if host is not None else f"localhost:{self.page.port}"})
        answer = connection.getresponse()
        return answer.status, dict(answer.getheaders()), answer.read()

    def waiting(self, request: dict) -> dict:
        threading.Thread(target=self.book.ask, args=(request, 10), daemon=True).start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if listed := self.book.listed():
                return listed[0]
            time.sleep(0.05)
        self.fail("the request did not show as pending")

    def test_page_shows_the_open_call_escaped(self):
        entry = self.waiting(HOSTILE)
        status, headers, body = self.get("/")
        text = body.decode("utf-8")
        self.assertEqual((status, headers["Content-Type"]), (200, "text/html; charset=utf-8"))
        for raw in ("<script>alert", "<i>1</i>", "Bash<b>", "<img src=x>"):
            self.assertNotIn(raw, text)
        for shown in ("&lt;script&gt;alert(1)&lt;/script&gt;", "s-&lt;i&gt;1&lt;/i&gt;", "Bash&lt;b&gt;", "/work/&lt;img src=x&gt;", "a &amp; \\&quot;b\\&quot; &#x27;c&#x27;", entry["id"]):
            self.assertIn(shown, text)
        self.assertIn(f'<li id="call-{entry["id"]}">', text)
        self.assertEqual(text.count("<script"), 1)
        self.assertIn('<script src="/page.js"></script>', text)

    def test_the_list_of_calls_draws_no_number_outside_the_frame_of_a_call(self):
        self.waiting(HOSTILE)
        self.assertIn("<ol><li id=", self.get("/")[2].decode("utf-8"))
        self.assertIn("ol{list-style:none;padding:0}", self.get("/page.css")[2].decode("utf-8"))

    def test_page_lists_the_open_calls_as_json_with_the_exact_input(self):
        self.waiting(HOSTILE)
        status, headers, body = self.get("/pending")
        self.assertEqual((status, headers["Content-Type"]), (200, "application/json"))
        self.assertEqual(json.loads(body)[0]["request"], verifier.hashed_fields(HOSTILE))

    def test_page_sends_a_strict_policy_on_every_answer(self):
        for path in ("/", "/pending", "/page.css", "/nothing"):
            with self.subTest(path):
                status, headers, _ = self.get(path)
                self.assertEqual(status, 404 if path == "/nothing" else 200)
                self.assertEqual(headers["Content-Security-Policy"], page.POLICY)
                self.assertNotIn("unsafe", headers["Content-Security-Policy"])
                self.assertEqual((headers["X-Content-Type-Options"], headers["Cache-Control"]), ("nosniff", "no-store"))

    def test_page_refuses_a_host_that_is_not_localhost_and_its_port(self):
        self.waiting(HOSTILE)
        port = self.page.port
        for host in (f"127.0.0.1:{port}", "localhost", f"localhost:{port + 1}", "evil.example", f"evil.example:{port}", f"LOCALHOST:{port}", ""):
            for path in ("/", "/pending"):
                with self.subTest(host=host, path=path):
                    status, _, body = self.get(path, host)
                    self.assertEqual(status, 403)
                    self.assertNotIn(b"alert", body)
        with socket.create_connection(("127.0.0.1", port), timeout=10) as raw:
            raw.sendall(b"GET /pending HTTP/1.0\r\n\r\n")
            answer = raw.makefile("rb").read()
        self.assertTrue(answer.startswith(b"HTTP/1.0 403"), answer[:40])
        self.assertNotIn(b"alert", answer)

    def test_page_port_comes_from_the_steer_it_config(self):
        config = self.root / "steer-it" / "config.toml"
        config.parent.mkdir()
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root)}):
            self.assertEqual(page.configured_port(), page.DEFAULT_PORT)
            config.write_text("[page]\nport = 9123\n")
            self.assertEqual(page.configured_port(), 9123)
            for bad in ("[page]\nport = 'x'\n", "[page]\nport = 70000\n", "[page]\nport = true\n", "page = 1\n", "[page\n"):
                with self.subTest(bad=bad):
                    config.write_text(bad)
                    with self.assertRaises(ValueError):
                        page.configured_port()


class ServedPageTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        self.place = self.root / "run"
        (self.root / "keys").mkdir(mode=0o700)
        (self.root / "config" / "steer-it").mkdir(parents=True)
        self.env = {**os.environ, "STEER_IT_VERIFIER_DIR": str(self.place), "XDG_CONFIG_HOME": str(self.root / "config")}
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.server, "stop")

    def server(self, action: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "steer_it", "server", action], capture_output=True, text=True, env=self.env, timeout=30)

    def configure(self, port: int) -> None:
        (self.root / "config" / "steer-it" / "config.toml").write_text(f"[page]\nport = {port}\n")

    def test_server_start_serves_the_page_at_the_configured_port(self):
        self.configure(0)
        self.assertEqual(self.server("start").returncode, 0)
        origin = (self.place / "page").read_text().strip()
        port = int(origin.rsplit(":", 1)[1])
        self.assertEqual(origin, f"http://localhost:{port}")
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        self.addCleanup(connection.close)
        connection.request("GET", "/", headers={"Host": f"localhost:{port}"})
        self.assertEqual(connection.getresponse().status, 200)
        self.assertEqual(self.server("stop").returncode, 0)
        self.assertFalse((self.place / "page").exists())

    def test_server_start_fails_with_a_message_when_the_port_is_taken(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen(1)
            self.configure(taken.getsockname()[1])
            started = time.monotonic()
            result = self.server("start")
            self.assertEqual(result.returncode, 1)
            self.assertLess(time.monotonic() - started, 8)
            self.assertIn(f"port {taken.getsockname()[1]} is taken. Stop that program, then run steer server start", result.stderr)
            self.assertIn("cannot serve the page", (self.place / "server.log").read_text())

    def test_server_start_names_no_step_when_the_port_belongs_to_a_server_of_the_same_person(self):
        self.configure(0)
        self.assertEqual(self.server("start").returncode, 0)
        port = int((self.place / "page").read_text().strip().rsplit(":", 1)[1])
        self.configure(port)
        first, self.env = self.env, {**self.env, "STEER_IT_VERIFIER_DIR": str(self.root / "other")}
        try:
            result = self.server("start")
        finally:
            self.env = first
        self.assertEqual((result.returncode, result.stderr.strip()), (1, f"a STEER-IT server runs already on port {port}"))


if __name__ == "__main__":
    unittest.main()
