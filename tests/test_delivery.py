import inspect
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import claude, cli, delivery, herdr, masking, own_delivery, register, send
from steer_it.session import SourceError
from tests import test_send

BACKGROUND = "0e9e03d8-0000-4000-8000-000000000001"
FIXTURES = Path(__file__).parent / "fixtures" / "herdr"
ALLOWED = {("agent", "list"), ("pane", "read"), ("agent", "prompt"), ("pane", "process-info")}
FAKE = """
import json, os, sys
plan = json.loads(open(os.environ["FAKE_HERDR"]).read())
with open(plan["log"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
words = tuple(sys.argv[1:3])
if words not in {("agent", "list"), ("pane", "read"), ("agent", "prompt"), ("pane", "process-info")}:
    sys.exit(97)
if words == ("agent", "list"):
    print(json.dumps({"id": "x", "result": {"type": "agents", "agents": plan["agents"]}}))
elif words == ("pane", "process-info"):
    print(json.dumps({"id": "x", "result": {"type": "pane_process_info", "process_info": {"foreground_processes": [{"name": "claude", "pid": 7}]}}}))
elif words == ("pane", "read"):
    form = sys.argv[sys.argv.index("--format") + 1]
    count = plan["log"] + "." + form
    seen = int(open(count).read()) if os.path.exists(count) else 0
    open(count, "w").write(str(seen + 1))
    screens = plan["screens"][form]
    if screens is None:
        print("pane not found", file=sys.stderr)
        sys.exit(1)
    sys.stdout.write(screens[min(seen, len(screens) - 1)])
else:
    print(plan["prompt"]["out"], file=sys.stderr)
    print(plan["prompt"].get("stdout", ""))
    sys.exit(plan["prompt"]["code"])
"""
HEAD = "\n ▐▛███▛█   Claude Code\n\n── you · 1 · 10:00 ─────────────\n❯ an earlier order\n\n● Done.\n\n"
FOOT = "   Haiku · ctx 0%\n  ⏸ manual mode on\n"


def screen(name: str, form: str) -> str:
    return HEAD + (FIXTURES / f"{name}.{'ansi' if form == 'ansi' else 'txt'}").read_text(encoding="utf-8") + FOOT


def pane(kind: str = "claude", status: str = "idle", session: str = "s-pear", pane_id: str = "w1:p2") -> dict:
    return {"agent": kind, "agent_status": status, "agent_session": {"value": session}, "pane_id": pane_id}


class Fake:
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.bin = Path(folder.name)
        program = self.bin / "herdr"
        program.write_text(f"#!{sys.executable}\n{FAKE}", encoding="utf-8")
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
        self.log = self.bin / "calls.log"
        environment = mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}", "FAKE_HERDR": str(self.bin / "plan.json"), "XDG_RUNTIME_DIR": str(self.bin / "none")})
        environment.start()
        self.addCleanup(environment.stop)
        sessions = mock.patch.object(claude, "_entries", return_value=[{"pid": 1, "name": "pear", "sessionId": "s-pear"}])
        sessions.start()
        self.addCleanup(sessions.stop)
        self.addCleanup(self.only_allowed_calls)

    def plan(self, name: str | None = "claude-empty", agents: list | None = None, text: str | None = None, ansi: list | None = None, prompt: tuple = (0, "", "")):
        plan = {
            "log": str(self.log),
            "agents": [pane()] if agents is None else agents,
            "screens": {"text": None if text is None and name is None else [text if text is not None else screen(name, "text")], "ansi": ansi if ansi is not None else (None if name is None else [screen(name, "ansi")])},
            "prompt": {"code": prompt[0], "out": prompt[1], "stdout": prompt[2]},
        }
        (self.bin / "plan.json").write_text(json.dumps(plan), encoding="utf-8")

    def calls(self) -> list[list[str]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.is_file() else []

    def prompts(self) -> list[list[str]]:
        return [call for call in self.calls() if call[:2] == ["agent", "prompt"]]

    def only_allowed_calls(self):
        self.assertEqual([call for call in self.calls() if tuple(call[:2]) not in ALLOWED], [])

    def refused(self, why: str):
        with self.assertRaises(delivery.Refused) as caught:
            delivery.deliver("pear", "Order to pear on plum-4.")
        self.assertIn(why, str(caught.exception))
        self.assertEqual(self.prompts(), [])


class Delivery(Fake, unittest.TestCase):
    def test_delivers_only_at_an_empty_claude_input(self):
        self.plan()
        self.assertEqual(delivery.deliver("pear", "Order to pear on plum-4.\nGoal: Build plum-4."), "w1:p2")
        self.assertEqual(self.prompts(), [["agent", "prompt", "w1:p2", "Order to pear on plum-4.\nGoal: Build plum-4."]])
        self.assertEqual([call[:2] for call in self.calls()], [["agent", "list"], ["pane", "read"], ["pane", "read"], ["pane", "read"], ["agent", "prompt"], ["pane", "read"]])

    def test_delivers_under_a_rule_that_holds_the_session_name(self):
        self.plan("claude-empty-named")
        self.assertEqual(delivery.deliver("pear", "Order to pear on plum-4."), "w1:p2")

    def test_refuses_a_rule_that_holds_another_name(self):
        self.plan("claude-empty-named")
        with mock.patch.object(claude, "_entries", return_value=[{"pid": 1, "name": "plum", "sessionId": "s-pear"}]):
            with self.assertRaises(delivery.Refused) as caught:
                delivery.deliver("plum", "Order to plum on plum-4.")
        self.assertIn("the input of plum holds text", str(caught.exception))
        self.assertEqual(self.prompts(), [])

    def attached(self, command, named=True, **changes):
        place = self.bin / "proc" / "7"
        place.mkdir(parents=True, exist_ok=True)
        (place / "cmdline").write_bytes("\0".join(command).encode() + b"\0")
        agent = {"agent": "claude", "agent_status": "done", "pane_id": "w1:p5"} | changes
        self.plan("claude-empty-named" if named else "claude-empty", agents=[pane(session="s-other"), agent])

    def deliver_to_background(self):
        with mock.patch.object(herdr, "PROCESSES", self.bin / "proc"), mock.patch.object(claude, "_entries", return_value=[{"pid": 1, "name": "pear", "sessionId": BACKGROUND}]):
            return delivery.deliver("pear", "Order to pear on plum-4.")

    def test_delivers_into_the_pane_that_attaches_to_the_session_when_herdr_reports_no_id(self):
        self.attached(["claude", "attach", BACKGROUND[:8]])
        self.assertEqual(self.deliver_to_background(), "w1:p5")
        self.assertEqual(self.prompts(), [["agent", "prompt", "w1:p5", "Order to pear on plum-4."]])

    def test_a_silent_pane_gets_nothing_unless_it_attaches_to_this_session(self):
        own = ["claude", "attach", BACKGROUND[:8]]
        for why, command, changes in (
            ("a session with the same name", ["claude", "attach", "0e9e03d9"], {}),
            ("a short id", ["claude", "attach", BACKGROUND[:7]], {}),
            ("a name", ["claude", "attach", "pear"], {}),
            ("another command", ["claude", "logs", BACKGROUND[:8]], {}),
            ("another program", ["less", "attach", BACKGROUND[:8]], {}),
            ("more words", ["claude", "attach", BACKGROUND[:8], "more"], {}),
            ("an own session", ["claude"], {}),
            ("another reported session", own, {"agent_session": {"value": "s-plum"}}),
            ("another tool", own, {"agent": "codex"}),
        ):
            with self.subTest(why=why):
                self.attached(command, **changes)
                with self.assertRaises(delivery.Refused) as caught:
                    self.deliver_to_background()
                self.assertIn("0 Herdr panes show the session pear", str(caught.exception))
                self.assertEqual(self.prompts(), [])

    def test_an_attached_pane_is_refused_when_two_running_sessions_have_the_name(self):
        self.attached(["claude", "attach", BACKGROUND[:8]])
        two = [{"pid": 1, "name": "pear", "sessionId": BACKGROUND}, {"pid": 2, "name": "pear", "sessionId": "s-twin"}]
        with mock.patch.object(herdr, "PROCESSES", self.bin / "proc"), mock.patch.object(claude, "_entries", return_value=two), self.assertRaises(delivery.Refused) as caught:
            delivery.deliver("pear", "Order to pear on plum-4.", BACKGROUND)
        self.assertIn("0 Herdr panes show the session pear", str(caught.exception))
        self.assertEqual(self.prompts(), [])

    def test_an_attached_pane_is_refused_when_its_input_does_not_name_the_session(self):
        self.attached(["claude", "attach", BACKGROUND[:8]], named=False)
        with self.assertRaises(delivery.Refused) as caught:
            self.deliver_to_background()
        self.assertIn("the input of pear holds text or is not on screen", str(caught.exception))
        self.assertEqual(self.prompts(), [])

    def test_refuses_an_earlier_message_under_its_header(self):
        self.plan(ansi=[HEAD + "── you · 2 · 10:01 ───\n❯ \x1b[2mold\x1b[0m\n────\n"])
        self.refused("the input of pear holds text")

    def test_an_empty_input_with_nothing_after_the_mark_is_empty(self):
        self.plan(ansi=[HEAD + "────\n❯\x1b[0m \n────\n" + FOOT], text=HEAD + "────\n❯\n────\n" + FOOT)
        self.assertEqual(delivery.deliver("pear", "Order to pear on plum-4."), "w1:p2")

    def test_refuses_a_permission_prompt_that_herdr_missed(self):
        self.plan("claude-permission")
        self.refused('shows "esc to cancel"')

    def test_refuses_a_question_dialog(self):
        self.plan("claude-question")
        self.refused('shows "esc to cancel"')

    def test_refuses_each_dialog_marker(self):
        for marker in delivery.MARKERS:
            with self.subTest(marker=marker):
                self.log.unlink(missing_ok=True)
                self.plan(text=HEAD + f"  {marker.upper()}\n" + screen("claude-empty", "text"))
                self.refused(f'shows "{marker}"')

    def test_refuses_a_permission_prompt_even_without_its_markers(self):
        dialog = screen("claude-permission", "ansi")
        self.plan(text=HEAD + "nothing to see\n", ansi=[dialog])
        self.refused("the input of pear holds text or is not on screen")

    def test_refuses_a_half_typed_line(self):
        self.plan("claude-half-typed")
        self.refused("the input of pear holds text")

    def test_refuses_a_suggestion_that_is_not_drawn_dim(self):
        self.plan(ansi=[screen("claude-empty", "text")])
        self.refused("the input of pear holds text")

    def test_refuses_typed_text_before_a_dim_tail(self):
        self.plan(ansi=[HEAD + "────\n❯ ok\x1b[2m please\x1b[0m\n────\n" + FOOT])
        self.refused("the input of pear holds text")

    def test_refuses_a_screen_that_changed(self):
        self.plan(ansi=[screen("claude-empty", "ansi"), screen("claude-half-typed", "ansi")])
        self.refused("changed between two reads")

    def test_a_changed_footer_is_not_a_change(self):
        self.plan(ansi=[screen("claude-empty", "ansi"), screen("claude-empty", "ansi").replace("ctx 0%", "ctx 1%")])
        self.assertEqual(delivery.deliver("pear", "Order to pear on plum-4."), "w1:p2")

    def test_refuses_an_unreadable_screen(self):
        self.plan(None)
        self.refused("could not read the pane of pear")

    def test_refuses_an_answer_it_cannot_use(self):
        self.plan(agents=[{"agent": "claude", "agent_status": "idle", "agent_session": {"value": "s-pear"}}])
        self.refused("could not read the pane of pear")

    def test_refuses_a_dialog_that_opens_before_the_second_read(self):
        self.plan(ansi=[screen("claude-empty", "ansi"), screen("claude-permission", "ansi")])
        self.refused('shows "esc to cancel"')

    def test_refuses_codex_and_copilot_until_measured(self):
        for kind in ("codex", "copilot"):
            with self.subTest(kind=kind):
                self.plan(agents=[pane(kind=kind)])
                self.refused("not a Claude pane")

    def test_refuses_a_pane_that_is_not_idle(self):
        for status in ("working", "blocked", "unknown"):
            with self.subTest(status=status):
                self.plan(agents=[pane(status=status)])
                self.refused(f"reports pear as {status}")

    def test_refuses_a_name_without_exactly_one_pane(self):
        for agents in ([], [pane(), pane(pane_id="w1:p3")], [pane(session="s-other")]):
            with self.subTest(count=len(agents)):
                self.plan(agents=agents)
                self.refused("Herdr panes show the session pear")

    def test_an_agent_blocked_reply_is_a_refusal(self):
        for stderr, stdout in (('{"error":{"code":"agent_blocked"}}', ""), ("a warning", '{"error":{"code":"agent_blocked"}}')):
            with self.subTest(stdout=stdout):
                self.plan(prompt=(1, stderr, stdout))
                with self.assertRaises(delivery.Refused) as caught:
                    delivery.deliver("pear", "Order to pear on plum-4.")
                self.assertIn("waits on a dialog", str(caught.exception))

    def test_a_failed_prompt_call_is_unclear(self):
        self.plan(prompt=(1, '{"error":{"code":"timeout"}}', ""))
        with self.assertRaises(delivery.Unclear) as caught:
            delivery.deliver("pear", "Order to pear on plum-4.")
        self.assertIn("may be typed in pane w1:p2", str(caught.exception))

    def test_the_codex_and_copilot_screens_are_refused(self):
        for name, kind in (("codex-empty", "codex"), ("codex-half-typed", "codex"), ("codex-working", "codex"), ("copilot-trust", "copilot")):
            with self.subTest(name=name):
                self.plan(name, agents=[pane(kind=kind)])
                self.refused("not a Claude pane")
        self.assertIn("trust", screen("copilot-trust", "text").lower())

    def test_the_codex_approval_prompt_is_refused(self):
        self.plan("codex-approval", agents=[pane(kind="codex", status="blocked")])
        self.refused("not a Claude pane")
        self.plan("codex-approval", agents=[pane(kind="claude")])
        self.refused("may be a dialog that only the person answers")
        self.assertEqual(self.prompts(), [])

    def test_the_copilot_screens_are_refused(self):
        for name in ("copilot-empty", "copilot-half-typed", "copilot-permission"):
            for status in ("idle", "blocked"):
                with self.subTest(name=name, status=status):
                    self.plan(name, agents=[pane(kind="copilot", status=status)])
                    self.refused("not a Claude pane")
        self.plan("copilot-half-typed", agents=[pane(kind="claude")])
        self.refused("the input of pear holds text")
        self.plan("copilot-permission", agents=[pane(kind="claude")])
        self.refused("may be a dialog that only the person answers")
        self.assertEqual(self.prompts(), [])
        self.assertIn("Do you want to run this command?", screen("copilot-permission", "text"))

    def test_never_sends_keys(self):
        source = inspect.getsource(delivery) + inspect.getsource(herdr.agents) + inspect.getsource(herdr.screen) + inspect.getsource(herdr.prompt)
        for word in ("send-keys", "send-text", '"run"', "keys"):
            self.assertNotIn(word, source)
        self.plan("claude-permission")
        with self.assertRaises(delivery.Refused):
            delivery.deliver("pear", "Order to pear on plum-4.")
        self.assertTrue({tuple(call[:2]) for call in self.calls()} <= ALLOWED)


class Told(Fake, unittest.TestCase):
    def told(self, text: str = "Order to pear on plum-4.", session: str | None = None) -> delivery.Result:
        return delivery.send("pear", text, session)

    def not_sent(self, why: str, text: str = "Order to pear on plum-4.", session: str | None = None) -> delivery.Result:
        result = self.told(text, session)
        self.assertEqual((result.state, result.at, result.name, result.read), ("not sent", None, "pear", None))
        self.assertIn(why, result.reason)
        self.assertEqual(len(result.reason.splitlines()), 1)
        self.assertEqual(self.prompts(), [])
        return result

    def test_a_typed_text_is_sent_with_its_time_and_its_session(self):
        for session in (None, "s-pear"):
            with self.subTest(session=session):
                self.log.unlink(missing_ok=True)
                self.plan()
                before = time.time()
                result = self.told(session=session)
                self.assertTrue(before <= result.at <= time.time())
                self.assertEqual((result.state, result.reason, result.tool, result.session, result.name, result.pane), ("sent", "", "claude", "s-pear", "pear", "w1:p2"))
                self.assertEqual(self.prompts(), [["agent", "prompt", "w1:p2", "Order to pear on plum-4."]])

    def test_read_is_never_claimed(self):
        self.plan()
        result = self.told()
        self.assertIsNone(result.read)
        self.assertEqual(result.read_missing, "STEER-IT reads no conversation, so it does not know if the session read it")

    def test_an_empty_text_is_not_sent(self):
        self.plan()
        for text in ("", "  ", "\n\t\n"):
            with self.subTest(text=text):
                self.not_sent("the text is empty", text)
        self.assertEqual(self.calls(), [])

    def test_a_session_that_waits_or_holds_text_gets_nothing(self):
        for name, status, why in (("claude-permission", "idle", 'shows "esc to cancel"'), ("claude-question", "idle", 'shows "esc to cancel"'), ("claude-empty", "blocked", "reports pear as blocked"), ("claude-half-typed", "idle", "holds text")):
            with self.subTest(name=name, status=status):
                self.plan(name, agents=[pane(status=status)])
                result = self.not_sent(why)
                self.assertEqual((result.tool, result.session, result.pane), ("claude", "s-pear", "w1:p2"))

    def test_another_tool_and_a_missing_pane_get_nothing(self):
        self.plan(agents=[pane(kind="codex")])
        self.assertEqual(self.not_sent("not a Claude pane").tool, "codex")
        self.plan(agents=[])
        self.assertEqual(self.not_sent("0 Herdr panes show the session pear").pane, "")

    def test_a_session_id_that_is_gone_gets_nothing_even_when_its_pane_is_still_listed(self):
        self.plan(agents=[pane(), pane(session="s-gone", pane_id="w1:p3")])
        result = self.not_sent("no running Claude session has the name pear and this id", session="s-gone")
        self.assertEqual(result.session, "s-gone")

    def test_a_session_that_claude_does_not_list_is_refused_with_the_tools_that_get_nothing(self):
        self.plan(agents=[pane(kind="codex")])
        for session in (None, "s-pear"):
            with self.subTest(session=session), mock.patch.object(claude, "_entries", return_value=[]):
                self.not_sent("no running Claude session has the name pear", session=session)
                self.assertIn("delivers to Codex and Copilot only in a STEER-IT tab", self.told(session=session).reason)

    def test_two_sessions_with_one_name_need_the_id(self):
        two = [{"pid": 1, "name": "pear", "sessionId": "s-pear"}, {"pid": 2, "name": "pear", "sessionId": "s-twin"}]
        self.plan(agents=[pane(), pane(session="s-twin", pane_id="w1:p3")])
        with mock.patch.object(claude, "_entries", return_value=two):
            self.assertEqual(self.not_sent("2 running Claude sessions have the name pear").session, "")
            self.assertEqual(self.told(session="s-twin").pane, "w1:p3")
        self.assertEqual([call[2] for call in self.prompts()], ["w1:p3"])

    def test_a_text_that_stays_in_the_input_after_enter_is_not_confirmed(self):
        empty = screen("claude-empty", "ansi")
        for last in (empty.replace("❯", "❯ Order to pear on plum-4.", 2), "no input here"):
            with self.subTest(last=last[-20:]), mock.patch.object(own_delivery, "WITHIN", 0.3):
                self.plan(ansi=[empty, empty, last])
                (self.bin / "calls.log.ansi").unlink(missing_ok=True)
                result = self.told()
                self.assertEqual((result.state, result.pane), ("typed, not confirmed", "w1:p2"))
                self.assertIn("did not get empty after Enter", result.reason)

    def test_a_text_that_no_program_can_take_is_not_sent(self):
        self.plan()
        for text in ("a" + chr(0) + "b", chr(0xD800), "x" * 3_000_000):
            with self.subTest(length=len(text)):
                self.not_sent("herdr could not start with this text", text)

    def test_an_end_without_a_clear_result_is_not_known(self):
        self.plan(prompt=(1, "timeout", ""))
        result = self.told()
        self.assertEqual((result.state, result.at, result.pane, result.session), ("typed, not confirmed", None, "w1:p2", "s-pear"))
        self.assertIn("Look at that pane before you send it again.", result.reason)
        self.assertEqual(len(self.prompts()), 1)

    def test_an_answer_that_is_no_text_is_not_known(self):
        self.plan()
        broken = UnicodeDecodeError("utf-8", b"?", 0, 1, "invalid start byte")
        with mock.patch.object(herdr, "prompt", side_effect=broken):
            self.assertEqual(self.told().state, "typed, not confirmed")

    def test_a_reason_holds_one_line_and_no_path(self):
        self.plan(prompt=(1, chr(27) + "failed\n  at /home/plum/.config/herdr/x.sock\n  and ~/orchard", ""))
        result = self.told()
        self.assertIn("failed at (path) and (path)", result.reason)
        self.assertTrue(result.reason.isprintable())
        self.assertNotIn("plum", result.reason)
        self.assertNotIn("orchard", result.reason)
        self.assertEqual(len(result.reason.splitlines()), 1)

    def test_no_path_and_no_secret_gets_through_in_a_shape_that_hides_it(self):
        escape = chr(27)
        shapes = {
            "escaped line": '{"error":{"message":"failed\\n/home/plum/.config/h.sock"}}',
            "colour": f"{escape}[31m/home/plum/.config/h.sock{escape}[0m",
            "after a letter": "socket/home/plum/h.sock",
            "home of a user": "~plum/.config",
            "no first slash": "home/plum/h.sock",
            "windows": "C:" + chr(92) + "Users" + chr(92) + "plum",
            "space": "/home/plum/My Files/plum.txt",
            "secret": "token=plum-1234567890",
            "split secret": f"tok{chr(0x200B)}en=plum-1234567890",
            "colour in a path": f"/home/{escape}[1mplum{escape}[0m/h.sock",
            "signs in a path": "/home/(plum)/x,plum;y=plum",
        }
        for shape, text in shapes.items():
            with self.subTest(shape=shape):
                self.plan(prompt=(1, text, ""))
                reason = self.told().reason
                self.assertNotIn("plum", reason)
                self.assertNotIn("[31m", reason)
                self.assertTrue(reason.endswith("Look at that pane before you send it again."), reason)

    def test_a_very_long_error_is_cut_before_it_is_cleaned(self):
        for word in ("a", "mysql ", "token "):
            with self.subTest(word=word), mock.patch.object(herdr, "prompt", side_effect=SourceError(word * 200_000)), mock.patch.object(masking, "masked", wraps=masking.masked) as masked:
                self.plan()
                self.assertEqual(self.told().state, "typed, not confirmed")
                self.assertLessEqual(max(len(call.args[0]) for call in masked.call_args_list), 2000)

    def test_only_the_foreign_error_is_cleaned_and_not_the_sentence_around_it(self):
        self.plan(agents=[pane(kind="codex")])
        for name in ("token-fix", "secret-scan", "password"):
            with self.subTest(name=name), mock.patch.object(claude, "_entries", return_value=[{"pid": 1, "name": name, "sessionId": "s-pear"}]):
                self.assertEqual(delivery.send(name, "text").reason, f"{name} is not a Claude pane; STEER-IT delivers to Claude panes only")

    def test_an_open_private_key_in_an_error_leaves_the_pane_to_look_at(self):
        self.plan(prompt=(1, "-----BEGIN PRIVATE KEY----- plum", ""))  # pragma: allowlist secret
        reason = self.told().reason
        self.assertNotIn("plum", reason)
        self.assertTrue(reason.endswith("may be typed in pane w1:p2. Look at that pane before you send it again."), reason)

    def test_the_sign_of_a_dialog_stays_readable_in_the_reason(self):
        self.plan()
        with mock.patch.object(herdr, "screen", return_value="Go on? [y/n]"):
            self.not_sent('shows "[y/n]"')

    def test_a_text_that_herdr_reads_as_an_option_is_not_sent(self):
        self.plan()
        for text in ("--help", "-h", " --wait"):
            with self.subTest(text=text):
                self.not_sent("starts with a minus sign", text)

    def test_an_empty_id_is_no_missing_id(self):
        self.plan()
        self.not_sent("and this id", session="")

    def test_a_list_of_panes_in_another_form_is_not_sent(self):
        for agents in (["pane"], [{**pane(), "agent_session": "s-pear"}]):
            with self.subTest(agents=agents):
                self.plan(agents=agents)
                self.not_sent("could not read the pane of pear")

    def test_the_name_in_the_result_holds_no_terminal_codes(self):
        self.plan()
        self.assertEqual(delivery.send("pe" + chr(27) + "ar", "text").name, "pear")

    def test_a_long_reason_keeps_the_step_at_its_end(self):
        self.plan(prompt=(1, "pear " * 500, ""))
        reason = self.told().reason
        self.assertLess(len(reason), 500)
        self.assertTrue(reason.endswith("may be typed in pane w1:p2. Look at that pane before you send it again."), reason)

    def test_a_list_of_sessions_that_fails_is_not_sent(self):
        self.plan()
        for session in (None, "s-pear"):
            with self.subTest(session=session), mock.patch.object(claude, "_entries", side_effect=SourceError("claude agents --json failed.")):
                self.not_sent("claude agents --json failed.", session=session)


class Through(Fake, unittest.TestCase):
    def setUp(self):
        test_send.Send.setUp(self)
        Fake.setUp(self)

    ledger = test_send.Send.ledger
    send = test_send.Send.send

    def lines(self) -> list[dict]:
        return [json.loads(line) for line in register.path().read_text().splitlines()]

    def test_delivers_and_notes_the_order(self):
        self.plan()
        code, out, _ = self.send(deliver=True)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("delivered to pear in Herdr pane w1:p2\nOrder to pear on plum-4.\n"))
        self.assertEqual(len(self.prompts()), 1)
        self.assertRegex(out.splitlines()[-1], r"^sent \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00 to the claude session s-pear\. Read: not known\. STEER-IT reads no conversation")
        self.assertEqual([line.get("refused") for line in self.lines()], [None])

    def test_a_refusal_prints_the_order_and_writes_the_reason(self):
        self.plan("claude-permission")
        code, out, err = self.send(deliver=True)
        self.assertEqual(code, 3)
        self.assertTrue(out.startswith("printed, not sent: steer send delivers only with --deliver."))
        self.assertIn("Order to pear on plum-4.", out)
        self.assertIn("not delivered:", err)
        self.assertIn('shows "esc to cancel"', self.lines()[-1]["refused"])
        self.assertEqual(self.prompts(), [])

    def test_an_unclear_result_does_not_ask_to_send_again(self):
        self.plan(prompt=(1, "timeout", ""))
        code, out, err = self.send(deliver=True)
        self.assertEqual((code, out), (4, ""))
        self.assertIn("Look at that pane", err)
        self.assertIn("may be typed", self.lines()[-1]["unclear"])
        self.assertNotIn("refused", self.lines()[-1])

    def test_without_deliver_it_calls_no_herdr(self):
        self.plan()
        code, _, _ = self.send()
        self.assertEqual(code, 0)
        self.assertEqual(self.calls(), [])



class Command(unittest.TestCase):
    def test_the_deliver_flag_reaches_send(self):
        for extra, wanted in (([], False), (["--deliver"], True)):
            with self.subTest(deliver=wanted), mock.patch.object(send, "run", return_value=0) as run:
                argv = ["steer-it", "send", "--order", "--to", "pear", "--record", "plum-4", "--repo", "orchard", *extra]
                with mock.patch.object(sys, "argv", argv):
                    self.assertEqual(cli.main(), 0)
                self.assertIs(run.call_args.kwargs["deliver"], wanted)


if __name__ == "__main__":
    unittest.main()
