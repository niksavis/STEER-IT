import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import background_list, claude, cli, codex, control, copilot, entries, role, role_choice, role_holder, seat, up
from steer_it.session import SourceError, state_folder, tokens

SAVED = {"tool": "codex", "model": "made-up-model", "effort": "high", "message": "water the trees", "autocompact": "200k"}
AGENTS = ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID", claude.TRACKER_SESSION, "HERDR_ENV")


class Workspace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.repo = self.root / "work"
        (self.repo / ".steer-it").mkdir(parents=True)
        (self.repo / ".steer-it" / "workspace.toml").write_text("")
        clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_") and name not in AGENTS}
        environment = mock.patch.dict(os.environ, {**clean, "HOME": str(self.root / "home"), "XDG_STATE_HOME": str(self.root / "state")}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True, env={name: value for name, value in os.environ.items() if not name.startswith("GIT_")})
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.repo)
        self.place = state_folder() / role_choice.FILE


class Choices(Workspace):
    def start(self, *given, code=0, **options):
        said, errors, seen = io.StringIO(), io.StringIO(), {}

        def begin(name, tool, sandbox, task, folder, *, in_cockpit, began):
            if began:
                began()
            prompt = task.get("prompt")
            seen.update(name=name, tool=tool, sandbox=sandbox, **task, **({"message": Path(prompt).read_text()} if prompt else {}))

        with (
            mock.patch.object(control, "_start", side_effect=begin), mock.patch.object(control.herdr, "inside", return_value=False),
            mock.patch.object(role, "check"), contextlib.redirect_stdout(said), contextlib.redirect_stderr(errors),
        ):
            self.assertEqual(control.start(*given, **options), code, errors.getvalue())
        self.said = said.getvalue() + errors.getvalue()
        return seen

    def test_a_role_without_saved_choices_has_the_defaults(self):
        self.assertEqual(role_choice.choices("orchestrator"), {"tool": "claude", "model": "", "effort": "", "message": "", "autocompact": ""})

    def test_saved_choices_come_back_for_their_role_only(self):
        role_choice.save("Orchestrator", SAVED)
        role_choice.save("overseer", {"tool": "claude", "model": "opus[1m]"})
        self.assertEqual(role_choice.choices("orchestrator"), SAVED)
        self.assertEqual(role_choice.choices("overseer"), {**role_choice.DEFAULTS, "model": "opus[1m]"})
        self.assertEqual(self.place.stat().st_mode & 0o777, 0o600)

    def test_a_broken_file_gives_the_defaults(self):
        self.place.parent.mkdir(parents=True)
        for held in (b"", b"{", b"[]", b"\xff", b'{"orchestrator": 3}', b'{"orchestrator": {"tool": "nosuch", "model": "x"}}', b'{"orchestrator": {"tool": ["claude"], "model": {}}}', b"[" * 100_000):
            with self.subTest(held=held[:40]):
                self.place.write_bytes(held)
                self.assertEqual(role_choice.choices("orchestrator"), role_choice.DEFAULTS)
                self.assertEqual(self.start("Orchestrator", None, None, role="orchestrator")["tool"], "claude")

    def test_one_bad_value_in_the_file_costs_only_itself(self):
        self.place.parent.mkdir(parents=True)
        self.place.write_text(json.dumps({"orchestrator": {**SAVED, "autocompact": "7", "model": "--dangerous", "sandbox": "full"}}))
        self.assertEqual(role_choice.choices("orchestrator"), {**SAVED, "autocompact": "", "model": ""})

    def test_a_value_that_would_stop_each_start_gives_its_default(self):
        self.place.parent.mkdir(parents=True)
        for held, lost in (
            ({"message": f"x{chr(0xD800)}y"}, "message"), ({"message": "  "}, "message"), ({"tool": "claude", "effort": "bogus"}, "effort"),
            ({"tool": "copilot", "autocompact": "200k"}, "autocompact"), ({"tool": "codex", "model": "a/b"}, "model"),
        ):
            with self.subTest(held=ascii(held)):
                self.place.write_text(json.dumps({"orchestrator": {**role_choice.DEFAULTS, **held}}))
                self.assertEqual(role_choice.choices("orchestrator")[lost], "")
                self.assertFalse(self.start("Orchestrator", None, None, role="orchestrator").get(lost))

    @contextlib.contextmanager
    def tools(self, running=(), herdr=False):
        listed, calls = [*running], []

        def run(*words):
            calls.append(words)
            listed.append({"name": "Orchestrator", "sessionId": "s1", "pid": os.getpid()})

        with (
            mock.patch.object(claude, "_entries", side_effect=lambda *_, **_more: listed), mock.patch.object(claude, "run_tool", side_effect=run), mock.patch.object(role, "check"),
            mock.patch.object(codex.wall, "around", return_value=["tool"]), mock.patch.object(codex, "_limits", return_value=[]), mock.patch.object(copilot, "_saved", return_value=[]),
            mock.patch.object(copilot, "_hidden_from_copilot", return_value=["copilot"]), mock.patch.object(codex, "run_as_itself", side_effect=lambda *words: calls.append(words)),
            mock.patch.object(copilot, "_open", side_effect=lambda *words: calls.append(words)), mock.patch.object(control.herdr, "inside", return_value=herdr),
            mock.patch.object(control.herdr, "open_tab", side_effect=lambda *words: calls.append(words)), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()),
        ):
            yield calls
        self.end_the_made_up_session(calls)

    def end_the_made_up_session(self, calls):
        entry = entries.read("Orchestrator")
        if entry:
            self.assertEqual(entry["process"]["pid"], os.getpid())
            self.assertTrue(entry["tool"] == "copilot" or (background_list.is_kind(entry) and calls), entry)
            entries.place("Orchestrator").unlink()

    def test_a_refused_command_replaces_no_saved_choice(self):
        role_choice.save("orchestrator", SAVED)
        refused = (
            ("Orchestrator", "copilot", None, {"effort": "bogus"}), ("Orchestrator", "copilot", None, {"autocompact": "200k"}), (None, "copilot", None, {}), ("Orchestrator", "codex", None, {"model": "a/b"}),
            ("Orchestrator", "codex", None, {"autocompact": "5"}), ("Orchestrator", "claude", None, {"effort": "bogus"}), ("Orchestrator", "claude", "read-only", {}), (None, "claude", None, {}), ("oak", "claude", None, {}),
        )
        for herdr in (False, True):
            for name, tool, sandbox, options in refused:
                with self.subTest(name=name, tool=tool, options=options, herdr=herdr), self.tools([{"name": "oak", "sessionId": "s9", "pid": os.getpid()}], herdr) as calls:
                    self.assertEqual(control.start(name, tool, sandbox, role="orchestrator", save=True, **options), 1)
                    self.assertEqual((calls, role_choice.choices("orchestrator")), ([], SAVED))

    def test_a_start_that_begins_is_saved_in_each_tool_and_place(self):
        message = self.root / "message.txt"
        message.write_text("water the trees")
        for tool in role_choice.TOOLS:
            for herdr in (False, True):
                with self.subTest(tool=tool, herdr=herdr), self.tools(herdr=herdr) as calls:
                    self.place.unlink(missing_ok=True)
                    self.assertEqual(control.start("Orchestrator", tool, None, role="orchestrator", save=True, model="made-up", prompt=str(message)), 0)
                    if tool == "claude":
                        self.assertEqual(json.loads((state_folder() / role_holder.FILE).read_text())["id"], "s1")
                    if herdr and tool != "claude":
                        self.assertFalse(self.place.exists())
                        self.assertEqual(self.in_the_tab(calls.pop()), 0)
                    self.assertIn("water the trees", " ".join(str(word) for call in calls for word in call))
                    self.assertEqual(role_choice.choices("orchestrator"), {**role_choice.DEFAULTS, "tool": tool, "model": "made-up", "message": "water the trees"})
                    self.assertEqual((message.read_text(), list((state_folder() / control.FIRST_MESSAGES).glob("*"))), ("water the trees", []))

    def in_the_tab(self, call):
        with mock.patch.object(sys, "argv", ["steer", *call[call.index("start"):]]):
            return cli.main()

    def test_a_tab_that_saves_starts_with_the_new_choices_and_not_with_the_old_ones(self):
        for tool, name in (("codex", "Orchestrator"), ("copilot", "Orchestrator")):
            for writes in (True, False):
                with self.subTest(tool=tool, writes=writes), self.tools(herdr=True) as calls:
                    held = {**SAVED, "tool": tool, "autocompact": "200k" if tool == "codex" else ""}
                    role_choice.save("orchestrator", held)
                    self.assertEqual(control.start(name, tool, None, role="orchestrator", save=True), 0)
                    self.assertEqual(role_choice.choices("orchestrator"), held)
                    with contextlib.nullcontext() if writes else mock.patch.object(role_choice, "_write", side_effect=SourceError("made-up")):
                        self.assertEqual(self.in_the_tab(calls.pop()), 0)
                    begun = " ".join(map(str, calls.pop()))
                    for old in ("made-up-model", "water the trees", "200000"):
                        self.assertNotIn(old, begun)
                    self.assertEqual(role_choice.choices("orchestrator"), {**role_choice.DEFAULTS, "tool": tool} if writes else held)

    def test_an_unsaved_start_takes_and_changes_no_saved_choice_in_each_place(self):
        for tool in role_choice.TOOLS:
            for herdr in (False, True):
                with self.subTest(tool=tool, herdr=herdr), self.tools(herdr=herdr) as calls:
                    held = {**SAVED, "tool": tool, "autocompact": "" if tool == "copilot" else "200k"}
                    role_choice.save("orchestrator", held)
                    self.assertEqual(control.start("Orchestrator", tool, None, role="orchestrator", unsaved=True), 0)
                    if herdr and tool != "claude":
                        self.assertEqual(self.in_the_tab(calls.pop()), 0)
                    begun = " ".join(str(word) for call in calls for word in call)
                    for old in ("made-up-model", "water the trees", "200000"):
                        self.assertNotIn(old, begun)
                    self.assertEqual(role_choice.choices("orchestrator"), held)

    def test_one_orchestrator_start_saves_in_each_place_and_a_refused_one_saves_nothing(self):
        places = {"this window": (False, {}), "hosted": (False, {control.engine.HOSTED: "1", control.engine.FROM_COCKPIT: "1"}), "herdr tab": (True, {})}
        for tool in role_choice.TOOLS:
            for place, (herdr, marks) in places.items():
                for held in (False, True):
                    with self.subTest(tool=tool, place=place, held=held), self.tools(herdr=herdr) as calls, mock.patch.object(claude, "attach"), mock.patch.dict(os.environ, marks):
                        role_choice.save("orchestrator", SAVED)
                        locked = []
                        with mock.patch.object(role_choice, "_write", side_effect=lambda chosen, write=role_choice._write: (locked.append(role._starts_now()), write(chosen))):
                            if held:
                                role._hold()
                            code = control.start("Orchestrator", tool, None, role="orchestrator", save=True, model="mine")
                            if herdr and tool != "claude":
                                self.assertEqual((code, role_choice.choices("orchestrator")), (0, SAVED))
                                code = self.in_the_tab(calls.pop())
                        self.assertEqual((code, bool(calls), locked), (1, False, []) if held else (0, True, [True]))
                        self.assertEqual(role_choice.choices("orchestrator"), SAVED if held else {**role_choice.DEFAULTS, "tool": tool, "model": "mine"})
                        role._place().unlink(missing_ok=True)

    def test_a_tab_whose_tool_is_missing_replaces_no_saved_choice(self):
        role_choice.save("orchestrator", SAVED)
        with self.tools(herdr=True) as calls:
            self.assertEqual(control.start("Orchestrator", "codex", None, role="orchestrator", save=True), 0)
            with mock.patch.object(codex.wall, "around", side_effect=SourceError("codex is not on PATH")):
                self.assertEqual(self.in_the_tab(calls.pop()), 1)
        self.assertEqual(role_choice.choices("orchestrator"), SAVED)

    def test_a_saved_size_for_copilot_is_refused_with_the_setting_that_copilot_has(self):
        with self.assertRaisesRegex(SourceError, "COPILOT_BACKGROUND_COMPACTION_THRESHOLD"):
            role_choice.checked("orchestrator", {"tool": "copilot", "autocompact": "200k"})

    def test_a_codex_tab_keeps_the_name_that_codex_itself_does_not_take(self):
        with self.tools(herdr=True) as calls:
            self.assertEqual(control.start("Orchestrator", "codex", None, role="orchestrator", save=True), 0)
            self.assertEqual(self.in_the_tab(calls[0]), 0)
            self.assertEqual(control.start("Orchestrator", None, None, role="orchestrator"), 0)
        self.assertEqual(len(calls), 3)
        for call in (calls[0], calls[2]):
            self.assertEqual(call[:2], ("Orchestrator", "codex"))
            self.assertNotIn("Orchestrator", call[2:])

    def test_a_choice_that_cannot_be_written_does_not_stop_the_session(self):
        with self.tools() as calls, mock.patch.object(role_choice, "_write", side_effect=SourceError("made-up")):
            self.assertEqual(control.start("Orchestrator", "claude", None, role="orchestrator", save=True), 0)
        self.assertEqual(len(calls), 1)

    def test_a_saved_codex_start_drops_the_name_too(self):
        self.assertIsNone(self.start("Orchestrator", "codex", None, role="orchestrator", save=True)["name"])
        self.assertEqual(role_choice.choices("orchestrator")["tool"], "codex")

    def test_a_value_that_no_start_can_use_is_not_saved(self):
        for kind, chosen in (
            ("worker", {}), ("orchestrator", {"tool": "nosuch"}), ("orchestrator", {"model": "--x"}), ("orchestrator", {"effort": "a b"}), ("orchestrator", {"autocompact": "20k"}),
            ("orchestrator", {"message": "a\0"}), ("orchestrator", {"message": "x" * 120_001}), ("orchestrator", {"model": 3}), ("orchestrator", {"tool": "copilot", "autocompact": "200k"}),
            ("orchestrator", {"full_access": "yes"}), ("orchestrator", {"sandbox": control.FULL_ACCESS}),
        ):
            with self.subTest(kind=kind, chosen=str(chosen)[:40]), self.assertRaises(SourceError):
                role_choice.save(kind, chosen)
        self.assertFalse(self.place.exists())

    def test_a_folder_that_takes_no_file_gives_a_message(self):
        (self.root / "state").write_text("no folder")
        with self.assertRaisesRegex(SourceError, "not saved"):
            role_choice.save("orchestrator", SAVED)

    def test_a_start_uses_each_saved_choice_that_it_leaves_out(self):
        role_choice.save("orchestrator", SAVED)
        seen = self.start(None, None, None, role="orchestrator")
        self.assertEqual({key: seen[key] for key in SAVED}, SAVED)
        self.assertIsNone(seen["sandbox"])
        self.assertIn("from your saved choices for the role orchestrator: tool, ", self.said)
        self.assertFalse(Path(seen["prompt"]).exists())

    def test_what_a_start_names_wins_over_what_is_saved(self):
        role_choice.save("orchestrator", SAVED)
        (self.root / "order.md").write_text("another order")
        seen = self.start(None, None, None, role="orchestrator", autocompact="300k", prompt=str(self.root / "order.md"))
        self.assertEqual((seen["model"], seen["effort"], seen["autocompact"], seen["message"]), ("made-up-model", "high", "300k", "another order"))
        self.assertTrue((self.root / "order.md").exists())
        self.assertEqual(self.start(None, None, None, role="orchestrator", model="other-model")["effort"], "high")

    def test_another_tool_takes_the_message_and_no_option_of_the_saved_tool(self):
        role_choice.save("orchestrator", SAVED)
        seen = self.start("Orchestrator", "claude", None, role="orchestrator")
        self.assertEqual((seen["name"], seen["tool"], seen["message"]), ("Orchestrator", "claude", "water the trees"))
        self.assertFalse({"model", "effort", "autocompact"} & {key for key, value in seen.items() if value})

    def test_a_saved_codex_starts_without_the_name_that_codex_does_not_take(self):
        role_choice.save("orchestrator", {"tool": "codex"})
        self.assertIsNone(self.start("Orchestrator", None, None, role="orchestrator")["name"])
        self.assertEqual(self.start("Orchestrator", "codex", None, role="orchestrator")["name"], "Orchestrator")

    def test_a_worker_and_a_session_without_a_role_use_no_saved_choice(self):
        self.place.parent.mkdir(parents=True)
        self.place.write_text(json.dumps({"worker": SAVED, "": SAVED}))
        for given in ({"role": "worker"}, {}):
            with self.subTest(given=given):
                seen = self.start("plum", None, None, **given)
                self.assertEqual((seen["tool"], seen.get("model"), seen.get("prompt")), ("claude", None, None))

    def test_save_keeps_exactly_the_options_of_the_command(self):
        role_choice.save("orchestrator", SAVED)
        (self.root / "order.md").write_text("count the trees")
        seen = self.start("Orchestrator", None, None, role="orchestrator", save=True, model="opus", prompt=str(self.root / "order.md"))
        self.assertEqual((seen["tool"], seen["model"], seen["message"]), ("claude", "opus", "count the trees"))
        self.assertEqual(role_choice.choices("orchestrator"), {**role_choice.DEFAULTS, "model": "opus", "message": "count the trees"})
        self.start("Orchestrator", None, None, role="orchestrator", save=True)
        self.assertEqual(role_choice.choices("orchestrator"), role_choice.DEFAULTS)

    def test_an_agent_and_a_start_without_such_a_role_save_nothing(self):
        for given, variables in (({"role": "worker"}, {}), ({}, {}), ({"role": "orchestrator"}, {"CLAUDECODE": "1"}), ({"role": "orchestrator"}, {"CODEX_THREAD_ID": "x"})):
            with self.subTest(given=given, variables=variables), mock.patch.dict(os.environ, variables):
                self.assertEqual(self.start("plum", "claude", None, code=1, save=True, **given), {})
        self.assertFalse(self.place.exists())

    def test_a_refused_start_leaves_no_message_behind(self):
        role_choice.save("orchestrator", {"message": "water the trees"})
        with mock.patch.object(role, "check", side_effect=SourceError("made-up refusal")), mock.patch("sys.stderr"):
            self.assertEqual(control.start("Orchestrator", None, None, role="orchestrator"), 1)
        self.assertEqual(list((state_folder() / control.FIRST_MESSAGES).glob("*")), [])

    def test_a_refused_start_keeps_the_message_that_the_command_names(self):
        folder = state_folder() / control.FIRST_MESSAGES
        folder.mkdir(parents=True)
        (folder / "order.txt").write_text("water the trees")
        with mock.patch.object(role, "check", side_effect=SourceError("made-up refusal")), mock.patch("sys.stderr"):
            self.assertEqual(control.start("Orchestrator", None, None, role="orchestrator", prompt=str(folder / "order.txt")), 1)
        self.assertTrue((folder / "order.txt").exists())

    def test_the_source_names_the_file_that_a_start_would_take(self):
        self.assertEqual(role_choice.source("orchestrator", "claude"), "built in")
        for place, told in ((self.root / "home/.claude/agents/orchestrator.md", "~/.claude/agents/orchestrator.md"), (self.repo / ".agents/roles/orchestrator.md", ".agents/roles/orchestrator.md")):
            place.parent.mkdir(parents=True)
            place.write_text("own text")
            self.assertEqual(role_choice.source("orchestrator", "claude"), told)
        self.assertEqual(role_choice.source("orchestrator", "codex"), ".agents/roles/orchestrator.md")
        os.chdir(self.root)
        self.assertEqual(role_choice.source("orchestrator", "claude"), "built in")


class Autocompact(unittest.TestCase):
    def test_a_size_is_a_number_of_tokens(self):
        self.assertEqual([tokens(size) for size in ("200k", "1M", "150000")], [200_000, 1_000_000, 150_000])
        for size in ("", "200", "99k", "20M", "auto", "-200k", "200 k", "2e5", "٢٠٠k"):
            with self.subTest(size=size), self.assertRaises(SourceError):
                tokens(size)

    def test_claude_code_gets_the_size_as_a_setting_that_a_restart_keeps(self):
        with mock.patch.object(claude, "_named", side_effect=[[], [{"sessionId": "s1"}]]), mock.patch.object(claude, "run_tool") as run, mock.patch("sys.stdout"):
            claude.start("plum", None, lambda session: None, autocompact="200k")
        [given] = [part for part in run.call_args.args if part.startswith("--settings=")]
        self.assertEqual(json.loads(given.removeprefix("--settings=")), {"env": {claude.TRACKER_SESSION: "plum"}, "autoCompactWindow": 200_000})

    def test_codex_gets_the_size_as_a_number(self):
        with mock.patch.object(codex.wall, "around", return_value=["codex"]), mock.patch.object(codex, "_limits", return_value=[]), mock.patch.object(codex, "run_as_itself") as run:
            codex.start(None, None, lambda thread: None, autocompact="200k")
        self.assertIn("model_auto_compact_token_limit=200000", run.call_args.args)
        with self.assertRaises(SourceError):
            codex.check(None, None, autocompact="5")

    def test_copilot_refuses_the_size_and_names_the_setting_that_it_has(self):
        self.assertEqual(role_choice.autocompact_note("copilot"), "Copilot has no such setting")
        self.assertEqual([role_choice.autocompact_note(tool) for tool in ("claude", "codex")], ["", ""])
        with self.assertRaisesRegex(SourceError, "COPILOT_BACKGROUND_COMPACTION_THRESHOLD"):
            copilot.check("plum", None, autocompact="200k")


class Up(Workspace):
    def up(self, text, code=0):
        file = self.repo / "steer-it.toml"
        file.write_text(text)
        errors, started = io.StringIO(), []

        def begin(name, tool, access, **task):
            started.append((name, tool, task))
            return 0

        with mock.patch.object(control, "reap"), mock.patch.object(claude, "names", return_value=set()), mock.patch.object(control, "start", side_effect=begin), mock.patch.object(up.up_tab, "of_steer_it", return_value=(None, "")), contextlib.redirect_stderr(errors):
            self.assertEqual(up.run(str(file)), code, errors.getvalue())
        self.said = errors.getvalue()
        return started

    def test_a_role_in_the_list_reaches_the_start_with_its_options(self):
        started = self.up('[[session]]\nname = "Orchestrator"\nrole = "orchestrator"\neffort = "high"\nautocompact = "200k"\n')
        self.assertEqual(started, [("Orchestrator", "claude", {"needs_herdr": True, "role": "orchestrator", "effort": "high", "autocompact": "200k"})])

    def test_a_list_without_a_tool_takes_the_saved_one(self):
        role_choice.save("orchestrator", {"tool": "copilot"})
        with mock.patch.object(up.herdr, "inside", return_value=False):
            self.up('[[session]]\nname = "Orchestrator"\nrole = "orchestrator"\n', code=1)
        self.assertIn("copilot needs a tab. STEER-IT is not open with tabs", self.said)

    def test_a_list_that_no_tool_can_follow_is_refused(self):
        for rest, told in (('role = "a"\nagent = "b"\n', "not both"), ('autocompact = "5"\n', "is no size"), ('autocompact = "auto"\n', "is no size"), ('tool = "copilot"\nautocompact = "200k"\n', "Copilot has no such setting")):
            with self.subTest(rest=rest):
                self.assertEqual(self.up('[[session]]\nname = "plum"\n' + rest, code=1), [])
                self.assertIn(told, self.said)

    def test_a_role_opens_in_this_window_with_the_saved_choices(self):
        role_choice.save("orchestrator", {"model": "opus", "autocompact": "200k", "message": "water the trees"})
        seen = []
        with mock.patch.object(role, "check"), mock.patch.object(role, "_live", return_value=[]), mock.patch.object(up.sys, "stdin") as given, mock.patch.object(up.sys, "stdout") as shown, mock.patch.object(claude, "run_as_itself", side_effect=lambda *words: seen.extend([*words, role._starts_now()])):
            given.isatty.return_value = shown.isatty.return_value = True
            self.up('[[session]]\nname = "Orchestrator"\nrole = "orchestrator"\nhere = true\n')
            self.assertTrue(seen.pop(), "the start holds the one Orchestrator seat")
            begun = len(seen)
            role._hold()
            self.up('[[session]]\nname = "Orchestrator"\nrole = "orchestrator"\nhere = true\n', code=1)
            self.assertIn("another Orchestrator starts now", self.said)
            self.assertEqual(len(seen), begun)
        self.assertEqual(json.loads((state_folder() / role_holder.FILE).read_text()), {"id": "", "process": [os.getpid(), seat.started(os.getpid())]})
        self.assertEqual(seen[:4], ["claude", "--name=Orchestrator", "--model=opus", "--autocompact=200k"])
        self.assertIn("orchestrator guard", seen[4])
        self.assertIn("# Orchestrator", seen[5])
        self.assertTrue(seen[-1].endswith("water the trees"))
