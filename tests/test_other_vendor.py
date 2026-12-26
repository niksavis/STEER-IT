import contextlib
import io
import os
import shlex
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

from steer_it import boxes, cli, entries, mail, mail_command
from steer_it.masking import masked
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

    def test_the_printed_command_gives_each_text_unchanged_in_a_shell(self) -> None:
        shells = [shell for shell in ("bash", "zsh") if shutil.which(shell)]
        self.assertIn("bash", shells)
        commands = self.asked("fig")
        for text in ("a\xa0b", "a" + chr(0x202F) + "b" + chr(0x3000) + "1", "one\ntwo\n", "one\r\ntwo", "it's \\ " + chr(0x1F468) + chr(0x200D) + chr(0x1F33E), "an\x1b[2Joak 'it", os.fsdecode(b"oak \xff7"), "=ls", "~"):
            for work, words in commands.items():
                err = self.said("O1", *words, text)[2]
                self.assertTrue(all(each.isprintable() or each == "\n" for each in err))
                for shell in shells:
                    with self.subTest(text=text, work=work, shell=shell):
                        ran = subprocess.run([shell, "-c", 'steer() { printf "%s\\0" "$@"; }; ' + err.partition("run: ")[2]], capture_output=True, check=True, timeout=30)
                        given = [os.fsdecode(each) for each in ran.stdout.split(b"\0")[:-1]]
                        self.assertEqual(given, ["mail", words[0], *ALLOWED, words[1], text])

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

    def test_a_name_that_looks_like_a_secret_keeps_no_text_back(self) -> None:
        for name in ("ReviewerForRelease2026", "sk-learn-port"):
            self.assertNotEqual(masked(name), name)
            entries.add(name, tool="copilot", folder="/work", conversation=name)
            for work, words in self.asked(name).items():
                with self.subTest(name=name, work=work):
                    code, out, err = self.said("O1", *words, f"an oak, {work}")
                    self.assertEqual((code, out), (1, ""))
                    self.assertIn(f"steer: {name} is a Copilot session", err)
                    self.assertEqual(self.said("O1", *shlex.split(err.partition("run: ")[2])[2:])[::2], (0, ""))
            self.assertEqual(sorted(self.arrived(name)), ["an oak, answer", "an oak, decline", "an oak, done", "an oak, send"])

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

    def test_a_name_that_went_to_another_tool_just_before_the_store_gets_nothing(self) -> None:
        self.end("W1")
        real = entries._lock

        @contextlib.contextmanager
        def changed_first() -> Iterator[None]:
            with mock.patch.object(entries, "_lock", real):
                entries.add("W1", tool="copilot", folder="/work", conversation="other")
            with real():
                yield

        text = "a private note"
        may_go = mail_command._permission(["send"], "W1", "W1", text, None)
        with mock.patch.object(entries, "_lock", changed_first), self.assertRaisesRegex(SourceError, "W1 is a Copilot session"):
            mail_command.Outside("O1", 1).send("W1", mail.NOTE, text, may_go)
        self.assertEqual(entries.read("W1")["tool"], "copilot")
        self.assertEqual(self.arrived("W1"), [])

    def test_a_name_that_was_set_free_just_before_the_store_keeps_no_text_for_the_next_session(self) -> None:
        self.end("W1")
        real, number = entries._lock, entries.read("W1")["number"]

        @contextlib.contextmanager
        def freed_first() -> Iterator[None]:
            with mock.patch.object(entries, "_lock", real):
                entries.close("W1", number, free=True)
            with real():
                yield

        text = "a private note"
        for kind, more in ((mail.NOTE, {}), (mail.QUESTION, {}), (mail.ORDER, {"record": "oak-1"})):
            with self.subTest(kind=kind):
                may_go = mail_command._permission(["send"], "W1", "W1", text, None)
                with mock.patch.object(entries, "_lock", freed_first), self.assertRaisesRegex(SourceError, "W1 has no box.*Nothing is stored"):
                    mail_command.Outside("O1", 1).send("W1", kind, text, may_go, **more)
        self.assertEqual(entries.read("W1")["tool"], "claude")
        self.assertEqual(mail._own_out("O1"), [])
        entries.add("W1", tool="copilot", folder="/work", conversation="other")
        self.assertEqual(self.arrived("W1"), [])

    def test_a_late_answer_does_not_go_to_the_next_session_with_the_name_of_the_asker(self) -> None:
        asked = mail.send("W1", "fig", mail.QUESTION, "may I?", tool="claude")[0]
        self.assertEqual(self.arrived("fig"), ["may I?"])
        old = mail._raw(mail._part("W1", "sent") / asked)
        self.end("W1")
        boxes.free("W1")
        entries.add("W1", tool="copilot", folder="/work", conversation="other")
        for number, false_question in enumerate((False, True)):
            with self.subTest(false_question=false_question):
                if false_question:
                    mail._replace(mail._part("W1", "out"), old, asked)
                key = mail.send("fig", "W1", mail.ANSWER, f"for the session before, {number}", of=asked, result="answered", tool="copilot")[0]
                self.assertEqual(self.arrived("W1"), [])
                self.assertEqual([state for message, state, _ in mail.states("fig") if message["id"] == key], [mail.REFUSED])

    def test_open_messages_of_a_claude_code_session_never_reach_a_copilot_session_with_its_name(self) -> None:
        keys = [mail.send("O1", "W1", mail.QUESTION, "private, carried", tool="claude")[0]]
        self.assertEqual(mail.carry(ALL), [])
        keys.append(mail.send("O1", "W1", mail.NOTE, "private, not carried", tool="claude")[0])
        self.end("W1")
        for gone in (False, True):
            with self.subTest(entry_is_gone=gone):
                if gone:
                    entries.place("W1").unlink()
                with self.assertRaisesRegex(SourceError, "the name W1 is not given again"):
                    entries.add("W1", tool="copilot", folder="/work", conversation="other")
        boxes.free("W1")
        entries.add("W1", tool="copilot", folder="/work", conversation="other")
        self.assertEqual(self.arrived("W1"), [])
        self.assertNotIn("private", "".join(path.read_text() for path in (mail._boxes() / "W1").rglob("*") if path.is_file()))
        self.assertEqual({one.message["id"].partition("~")[0] for one in mail.take("O1", 1, ALL)[0] if one.message["kind"] == mail.NOTICE}, set(keys))

    def test_a_text_that_no_box_takes_is_refused_for_its_own_reason(self) -> None:
        for words in self.asked("fig").values():
            for text, why in ((" ", "the text is empty"), ("oak " * 2049, "the text is longer than 8192 bytes")):
                with self.subTest(words=words, why=why):
                    code, out, err = self.said("O1", *words, text)
                    self.assertEqual((code, out), (1, ""))
                    self.assertTrue(err.startswith(f"steer: {why}"), err[:200])
        self.assertNotIn(TOKEN, self.said("O1", "send", TOKEN, "fig")[2])
        err = self.said("O1", "send", "fig", "an oak", "--order", TOKEN, *ALLOWED)[2]
        self.assertIn("finds something in the id of the record", err)
        self.assertNotIn(TOKEN, err)

    def test_each_message_names_the_coding_tool_of_its_sender(self) -> None:
        mail.send("fig", "O1", mail.QUESTION, "may I?", tool="claude")
        mail._part("fig", "given").joinpath(mail.START).write_text("{")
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
