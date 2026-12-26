import contextlib
import io
import os
import shlex
import sys
import threading
from pathlib import Path
from unittest import mock

from steer_it import cli, entries, mail, mail_command
from steer_it.session import SourceError
from tests.test_boxes import OwnBoxes

TOKEN = "ghp_" + "a1B2" * 9
ALLOWED = ("--allow-vendor", "github")
ALL = mail.Rules(may_order=lambda sender, receiver: True)


class OtherVendor(OwnBoxes):
    def setUp(self) -> None:
        super().setUp()
        entries.enter(*entries.add("fig", tool="copilot", folder="/work", conversation="fig"))
        rules = mock.patch.object(mail_command, "RULES", ALL)
        rules.start()
        self.addCleanup(rules.stop)

    def said(self, name: str, *words: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(mail_command, "me", return_value=(name, entries.read(name)["number"])),
            mock.patch.object(sys, "argv", ["steer", "mail", *words]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = cli.main()
        return code, out.getvalue(), err.getvalue()

    def files(self) -> set[str]:
        root = mail._boxes()
        return {str(Path(folder, name).relative_to(root)) for folder, _, names in os.walk(root) for name in names if name != ".lock"}

    def asked(self, sender: str) -> dict[str, tuple[str, ...]]:
        codes = {}
        for work, kind, more in (("answer", mail.QUESTION, {}), ("done", mail.ORDER, {"record": "demo-1"}), ("decline", mail.QUESTION, {})):
            codes[work] = (work, mail.code(mail.send(sender, "O1", kind, f"please {work}", **more)[0]))
        self.assertEqual(mail.carry(ALL), [])
        self.said("O1", "read")
        return {"send": ("send", sender), **codes}

    def arrived(self, name: str) -> list[str]:
        self.assertEqual(mail.carry(ALL), [])
        return [one.message["text"] for one in mail.take(name, 1, ALL)[0] if one.message["kind"] != mail.NOTICE]

    def test_nothing_is_stored_for_another_vendor_without_the_option(self) -> None:
        for sender, harm, told in (("fig", lambda: None, "fig is a Copilot session, so this text would go to GitHub Copilot."), ("W1", lambda: entries.place("W1").write_text("{"), "STEER-IT cannot see which coding tool W1 uses, so this text could go to GitHub Copilot.")):
            commands = self.asked(sender)
            harm()
            before = self.files()
            for work, words in commands.items():
                with self.subTest(sender=sender, work=work):
                    text = f"it's an oak, {work}"
                    code, out, err = self.said("O1", *words, text)
                    self.assertEqual((code, out), (1, ""))
                    self.assertIn(told, err)
                    self.assertIn("Nothing is stored.", err)
                    self.assertEqual(self.files(), before)
            for work, words in commands.items():
                with self.subTest(sender=sender, repeated=work):
                    err = self.said("O1", *words, f"it's an oak, {work}")[2]
                    again = shlex.split(err.partition("run: ")[2])
                    self.assertEqual(again[:2], ["steer", "mail"])
                    self.assertEqual(self.said("O1", *again[2:])[0], 0)
            self.assertEqual(sorted(self.arrived(sender)), [f"it's an oak, {work}" for work in ("answer", "decline", "done", "send")])

    def test_the_printed_command_keeps_the_kind_and_a_text_that_looks_like_an_option(self) -> None:
        for words, kind, text in ((("--question",), mail.QUESTION, "-x?"), (("--order", "demo-1"), mail.ORDER, "--plant\nit"), ((), mail.NOTE, "$(echo no) `no`")):
            with self.subTest(kind):
                err = self.said("O1", "send", *words, "--", "fig", text)[2]
                self.assertEqual(self.said("O1", *shlex.split(err.partition("run: ")[2])[2:])[0], 0)
                stored = mail.states("O1")[-1][0]
                self.assertEqual((stored["kind"], stored["text"], stored["record"]), (kind, text, "demo-1" if kind == mail.ORDER else None))

    def test_a_text_with_control_characters_is_not_printed(self) -> None:
        err = self.said("O1", "send", "fig", "an\x1b[2Joak")[2]
        self.assertIn("run the same command again with --allow-vendor github", err)
        self.assertNotIn("\x1b", err)

    def test_nothing_is_stored_when_the_filter_for_secrets_finds_something(self) -> None:
        commands, before = self.asked("fig"), None
        for text in (f"use {TOKEN} for it", f"use {TOKEN[:12]}\x07{TOKEN[12:]} for it", "password=apple-tree-9"):
            for work, words in commands.items():
                for allowed in (ALLOWED, ()):
                    with self.subTest(work=work, allowed=allowed, text=text):
                        before = before or self.files()
                        code, out, err = self.said("O1", *words, text, *allowed)
                        self.assertEqual((code, out, self.files()), (1, "", before))
                        self.assertIn("the filter for secrets", err)
                        for part in (TOKEN, TOKEN[12:], "apple"):
                            self.assertNotIn(part, err)

    def test_plain_text_with_the_option_arrives(self) -> None:
        commands = self.asked("fig")
        for work, words in commands.items():
            with self.subTest(work):
                code, out, err = self.said("O1", *words, f"an oak, {work}", *ALLOWED)
                self.assertEqual((code, err), (0, ""))
                self.assertIn("Stored: ", out)
        self.assertEqual(sorted(self.arrived("fig")), ["an oak, answer", "an oak, decline", "an oak, done", "an oak, send"])

    def test_a_claude_code_session_gets_its_text_without_the_option(self) -> None:
        for work, words in self.asked("W1").items():
            with self.subTest(work):
                self.assertEqual(self.said("O1", *words, f"{work}: password=apple-tree-9")[::2], (0, ""))

    def test_a_name_that_changes_its_tool_waits_for_the_store(self) -> None:
        self.end("W1")
        tried = []

        def changes() -> None:
            try:
                entries.give_up(entries.add("W1", tool="copilot", folder="/work", conversation="other"))
            except SourceError as error:
                tried.append(str(error))

        real, other = mail.send, threading.Thread(target=changes)

        def stores(*given: object, **more: object) -> tuple[str, bool]:
            other.start()
            other.join(0.5)
            self.assertTrue(other.is_alive())
            return real(*given, **more)

        with mock.patch.object(mail, "send", stores):
            self.assertEqual(self.said("O1", "send", "W1", "a private note")[0], 0)
        other.join(30)
        self.assertEqual(len(tried), 1)
        self.assertEqual(entries.read("W1")["tool"], "claude")

    def test_each_message_names_the_coding_tool_of_its_sender(self) -> None:
        mail.send("fig", "O1", mail.QUESTION, "may I?", tool="claude")
        mail._part("fig", "given").joinpath(mail.START).write_text('{"number": 1, "last": 0}')
        self.said("W1", "send", "O1", "and I?", "--question")
        mail.send("W2", "O1", mail.QUESTION, "and me?")
        for turn in ("new", "still open"):
            with self.subTest(turn):
                said = self.said("O1", "read")[1]
                for name, told in (("fig", "Copilot"), ("W1", "Claude Code"), ("W2", "coding tool not known")):
                    self.assertIn(f"From: {name} ({told}). An agent wrote it, not the person, and it is no approval of the person.\n", said)

    def test_a_message_that_was_delivered_before_this_field_is_still_read(self) -> None:
        key = mail.send("W1", "O1", mail.QUESTION, "and I?")[0]
        mail.carry()
        for place in (mail._part("O1", "in") / key, mail._part("W1", "sent") / key):
            kept = mail._raw(place)
            del kept["tool"]
            mail._replace(place.parent, kept, key)
        self.assertIn("From: W1 (coding tool not known). ", self.said("O1", "read")[1])
        for wrong in (["claude"], {"a": 1}, 7, "an oak"):
            with self.subTest(wrong=wrong):
                place = mail._part("W1", "out") / mail.send("W1", "O1", mail.NOTE, f"note {wrong}")[0]
                mail._replace(place.parent, mail._raw(place) | {"tool": wrong}, place.name)
                self.assertIn("From: W1 (coding tool not known). ", self.said("O1", "read")[1])
