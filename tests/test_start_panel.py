import os
import shlex
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from steerly import cockpit, opening, role, start_panel, watch
from steerly.session import Group, Session, SourceError

LIMIT = 10
UP, DOWN, LEFT, RIGHT = "\x1b[A", "\x1b[B", "\x1b[D", "\x1b[C"
TAB, BACK_TAB, ENTER, ESC, ERASE = "\t", "\x1b[Z", "\r", "\x1b", "\x7f"
CTRL_R = "\x12"


def installed(*tools: str):
    return lambda tool: f"/usr/bin/{tool}" if tool in tools else None


def allowed(tool: str, kind: str, folder: Path) -> start_panel.Verdict:
    return start_panel.Verdict()


def live(name: str, tool: str = "claude") -> Session:
    return Session(Group.IDLE, tool, name, "work", "", None, id=f"id-{name}")


def ended(name: str) -> Session:
    return Session(Group.STOPPED, "claude", name, "work", "", None, id=f"old-{name}")


class Workspace(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory(prefix="panel-")
        self.addCleanup(made.cleanup)
        self.root = Path(made.name).resolve()
        self.workspace = self.root / "work"
        (self.workspace / ".steerly").mkdir(parents=True)
        projects = "".join(f'[[project]]\npath = "{name}"\n' for name in ("orchard", "plum", "gone"))
        (self.workspace / ".steerly" / "workspace.toml").write_text(projects)
        for name in ("orchard", "plum"):
            (self.workspace / name).mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        log = shlex.quote(str(self.root / "started"))
        prompts = shlex.quote(str(self.root / "prompt"))
        keep = f'p=""; for a in "$@"; do [ "$p" = --prompt ] && /bin/cat "$a" > {prompts}; p="$a"; done'
        steer = self.bin / "steer"
        steer.write_text(f'#!/bin/sh\necho "$*|$PWD" >> {log}\n{keep}\necho "STARTED $*"\n')
        steer.chmod(0o755)
        patched = mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin"})
        patched.start()
        self.addCleanup(patched.stop)
        herdr = mock.patch.object(watch.herdr, "inside", return_value=False)
        herdr.start()
        self.addCleanup(herdr.stop)

    def starter(self, *tools: str, rule: start_panel.Rule = allowed) -> watch.Starter:
        return watch.Starter(self.workspace, opening.Opener(), installed(*(tools or ("claude",))), rule)

    def press(self, starter: watch.Starter, *keys: str, sessions: list[Session] | None = None, near: str = "") -> None:
        for key in keys:
            starter.press(key, sessions or [], near)

    def started(self, starter: watch.Starter) -> list[str]:
        if starter.running is not None:
            starter.running.join(LIMIT)
        place = self.root / "started"
        return place.read_text().splitlines() if place.exists() else []

    def shown(self, starter: watch.Starter, columns: int = 100, rows: int = 30) -> str:
        if starter.panel is not None:
            starter.panel.settle(starter.taken())
        return "\n".join(line.text for line in starter.box(columns, rows))

    def said(self, starter: watch.Starter) -> str:
        self.assertIsNotNone(starter.panel)
        return starter.panel.settle(starter.taken()).said() if starter.panel else ""


class Opens(Workspace):
    def test_s_opens_a_new_session_panel_with_each_field_on_its_own_line(self):
        starter = self.starter()
        self.press(starter, "s", near="plum")
        lines = [line.text for line in starter.box(100, 30)]
        self.assertIn("New session", lines[0])
        for label, value in (("Folder", "plum"), ("Tool", "claude"), ("Name", "plum"), ("First message", "optional")):
            self.assertEqual(len([line for line in lines if f" {label} " in line and value in line]), 1, (label, lines))
        self.assertEqual(self.said(starter), "will run: claude in plum as plum")
        self.assertIn("will run: claude in plum as plum", self.shown(starter))

    def test_s_then_enter_starts_claude_in_the_project_of_the_selected_row_with_a_free_name(self):
        starter = self.starter()
        sessions = [live("plum"), ended("plum-2")]
        self.press(starter, "s", ENTER, sessions=sessions, near="plum")
        self.assertIsNone(starter.panel)
        self.assertEqual(self.started(starter), [f"start plum-2 --tool claude --role worker|{self.workspace / 'plum'}"])
        self.assertEqual(starter.told, "STARTED start plum-2 --tool claude --role worker")

    def test_a_row_outside_the_projects_starts_in_the_first_project(self):
        starter = self.starter()
        self.press(starter, "s", ENTER, near="other")
        self.assertEqual(self.started(starter), [f"start orchard --tool claude --role worker|{self.workspace / 'orchard'}"])

    def test_the_suggested_name_takes_the_first_free_number(self):
        taken = {"orchard", "orchard-2", "orchard-4"}
        self.assertEqual(start_panel.suggested(self.workspace / "orchard", taken), "orchard-3")
        self.assertEqual(start_panel.suggested(self.workspace / "orchard", set()), "orchard")
        self.assertEqual(start_panel.suggested(Path("/x/my folder!"), set()), "my-folder")


class Fields(Workspace):
    def test_up_and_down_pick_the_folder_and_the_name_follows_it(self):
        starter = self.starter()
        self.press(starter, "s", DOWN)
        self.assertEqual(self.said(starter), "will run: claude in plum as plum")
        self.press(starter, UP, UP)
        self.assertEqual(self.said(starter), "cannot start: the folder gone does not exist")
        self.assertEqual(starter.panel.folder()[1] if starter.panel else "", "gone")

    def test_typing_a_path_in_the_folder_field_starts_there(self):
        elsewhere = self.workspace / "orchard" / "deep"
        elsewhere.mkdir()
        starter = self.starter()
        self.press(starter, "s", *str(elsewhere), ENTER)
        self.assertEqual(self.started(starter), [f"start deep --tool claude --role worker|{elsewhere}"])

    def test_left_and_right_pick_among_the_installed_tools_only(self):
        starter = self.starter("claude", "copilot")
        self.press(starter, "s", TAB, RIGHT)
        self.assertEqual(self.said(starter), "cannot start: copilot needs a window: run the cockpit with steer --host")
        self.press(starter, ENTER)
        self.assertEqual(self.started(starter), [])
        self.press(starter, RIGHT)
        self.assertEqual(self.said(starter), "will run: claude in orchard as orchard")
        self.press(starter, LEFT)
        self.assertIn("copilot", self.said(starter))

    def test_codex_in_host_mode_starts_without_a_name(self):
        hosting = mock.Mock()
        hosting.windows.return_value = []
        hosting.open.return_value = "@7"
        starter = watch.Starter(self.workspace, opening.Opener(hosting), installed("claude", "codex"), allowed)
        self.press(starter, "s", TAB, RIGHT)
        self.assertEqual(self.said(starter), "will run: codex in orchard (Codex names the session)")
        self.press(starter, ENTER)
        name, argv, _, key, place = hosting.open.call_args.args
        self.assertEqual(argv[1:], ["start", "--tool", "codex", "--role", "worker"])
        self.assertEqual((name, key), ("orchard", ""))
        self.assertEqual(place, self.workspace / "orchard")
        hosting.show.assert_called_once_with("@7")

    def test_the_name_can_be_edited_and_tab_and_shift_tab_move(self):
        starter = self.starter()
        self.press(starter, "s", TAB, TAB, *([ERASE] * 3), *"-kiwi")
        self.assertEqual(self.said(starter), "will run: claude in orchard as orch-kiwi")
        self.press(starter, BACK_TAB, BACK_TAB, DOWN)
        self.assertEqual(self.said(starter), "will run: claude in plum as orch-kiwi")
        self.press(starter, ENTER)
        self.assertEqual(self.started(starter), [f"start orch-kiwi --tool claude --role worker|{self.workspace / 'plum'}"])

    def test_the_first_message_goes_to_the_session_as_its_prompt(self):
        starter = self.starter()
        self.press(starter, "s", TAB, TAB, TAB, *"read the README, then wait", ENTER)
        argv = self.started(starter)[0].split("|")[0].split()
        self.assertEqual(argv[:6], ["start", "orchard", "--tool", "claude", "--role", "worker"])
        self.assertEqual(argv[6], "--prompt")
        self.assertEqual((self.root / "prompt").read_text(), "read the README, then wait\n")
        self.assertFalse(Path(argv[7]).exists())

    def test_ctrl_r_shows_the_role_and_record_with_worker_and_no_record(self):
        starter = self.starter()
        self.press(starter, "s")
        self.assertNotIn("Role", self.shown(starter))
        self.press(starter, CTRL_R)
        shown = self.shown(starter)
        self.assertRegex(shown, r"Role +worker")
        self.assertRegex(shown, r"Record +none")
        self.press(starter, TAB, TAB, "r")
        self.assertEqual(self.said(starter), "will run: claude in orchard as orchardr")

    def test_a_record_sends_the_claim_prompt_with_the_message(self):
        starter = self.starter()
        self.press(starter, "s", CTRL_R, TAB, TAB, TAB, *"hello", TAB, TAB, *"-$orchard-12;", ENTER)
        self.assertEqual(len(self.started(starter)), 1)
        said = (self.root / "prompt").read_text()
        self.assertIn("claim tracker record orchard-12 for this session", said)
        self.assertIn("run: steer state set --state working --item orchard-12", said)
        self.assertTrue(said.endswith("\n\nhello\n"), said)

    def test_the_overseer_starts_at_the_workspace_with_its_fixed_name_and_only_once(self):
        starter = self.starter()
        self.press(starter, "s", CTRL_R, TAB, TAB, TAB, TAB, RIGHT)
        self.assertEqual(self.said(starter), "will run: claude in work as Overseer, role overseer")
        self.press(starter, ENTER)
        self.assertEqual(self.started(starter), [f"start Overseer --tool claude --role overseer|{self.workspace}"])
        (self.root / "started").unlink()
        self.press(starter, "s", CTRL_R, TAB, TAB, TAB, TAB, LEFT, sessions=[live("Orchestrator")])
        self.assertEqual(self.said(starter), "cannot start: an Orchestrator is live, so the cockpit starts no second one")
        self.press(starter, ENTER, sessions=[live("Orchestrator")])
        self.assertIsNotNone(starter.panel)
        self.assertEqual(self.started(starter), [])

    def test_a_path_with_an_unknown_user_is_an_error_line_and_not_a_crash(self):
        starter = self.starter()
        self.press(starter, "s", *"~nosuchuser-x/dir")
        self.assertEqual(self.said(starter), "cannot start: the folder ~nosuchuser-x/dir does not exist")

    def test_codex_cannot_take_a_fixed_role_name(self):
        starter = self.starter("claude", "codex")
        self.press(starter, "s", TAB, RIGHT, CTRL_R, TAB, TAB, RIGHT)
        self.assertEqual(self.said(starter), "cannot start: codex names its own sessions, so it cannot start the Overseer")
        self.press(starter, ENTER)
        self.assertEqual(self.started(starter), [])


class RoleRule(Workspace):
    worker = Session(Group.IDLE, "claude", "orchard-1", "orchard", "", None, id="id-w", attach_id="bg9")

    def held(self, tool: str, kind: str, folder: Path) -> start_panel.Verdict:
        return start_panel.Verdict("", (self.worker,)) if kind == "worker" else start_panel.Verdict()

    def test_a_folder_with_a_live_worker_offers_that_worker_and_enter_shows_it(self):
        listed = Session(Group.IDLE, "claude", "orchard-1", "orchard", "as the cockpit lists it", None, id="id-w", attach_id="bg9")
        starter = self.starter(rule=self.held)
        self.press(starter, "s", sessions=[listed])
        self.assertEqual(self.said(starter), "orchard already has a worker: orchard-1. Enter opens it; Ctrl+R for another role")
        self.assertIn("[Enter] open it", self.shown(starter))
        self.press(starter, ENTER, sessions=[listed])
        self.assertIsNone(starter.panel)
        self.assertIs(starter.take_showing(), listed)
        self.assertIsNone(starter.take_showing())
        self.assertEqual(self.started(starter), [])

    def test_another_role_starts_where_a_worker_runs(self):
        starter = self.starter(rule=self.held)
        self.press(starter, "s", CTRL_R, TAB, TAB, TAB, TAB, RIGHT)
        self.assertEqual(self.said(starter), "will run: claude in work as Overseer, role overseer")
        self.press(starter, ENTER)
        self.assertEqual(self.started(starter), [f"start Overseer --tool claude --role overseer|{self.workspace}"])

    def test_ctrl_r_shows_the_role_from_a_text_field(self):
        starter = self.starter()
        self.press(starter, "s", TAB, TAB, CTRL_R)
        self.assertRegex(self.shown(starter), r"Role +worker")
        self.assertIn("[Ctrl+R] role", self.shown(starter))

    def test_copilot_without_a_worker_role_file_is_refused_before_the_start(self):
        hosting = mock.Mock()
        hosting.windows.return_value = []

        def rule(tool: str, kind: str, folder: Path) -> start_panel.Verdict:
            return start_panel.Verdict("no worker role file for copilot in this repository" if tool == "copilot" else "")

        starter = watch.Starter(self.workspace, opening.Opener(hosting), installed("claude", "copilot"), rule)
        self.press(starter, "s", TAB, RIGHT)
        self.assertEqual(self.said(starter), "cannot start: no worker role file for copilot in this repository")
        self.press(starter, ENTER)
        self.assertIsNotNone(starter.panel)
        hosting.open.assert_not_called()

    def test_the_role_rule_reads_the_refusals_of_steer_start(self):
        folder = self.workspace / "orchard"
        for raised, verdict in (
            (role.SecondWorker("refused", [self.worker]), start_panel.Verdict("", (self.worker,))),
            (role.NoRoleFile("refused"), start_panel.Verdict("no worker role file for copilot in this repository")),
            (SourceError("steer start --role needs a git repository; there is none above x"), start_panel.Verdict("steer start --role needs a git repository; there is none above x")),
            (None, start_panel.Verdict()),
        ):
            with self.subTest(raised=type(raised).__name__), mock.patch.object(start_panel.role, "check", side_effect=raised) as check:
                self.assertEqual(start_panel.role_rule("copilot", "worker", folder), verdict)
                check.assert_called_once_with("copilot", "worker", None, None, cwd=folder)

    def test_the_check_runs_beside_the_cockpit_and_enter_waits_for_it(self):
        gate = threading.Event()

        def slow(tool: str, kind: str, folder: Path) -> start_panel.Verdict:
            gate.wait(LIMIT)
            return start_panel.Verdict()

        starter = self.starter(rule=slow)
        self.press(starter, "s")
        panel = starter.panel
        self.assertIsNotNone(panel)
        if panel is not None:
            self.assertEqual(panel.plan(starter.taken()).said(), "will run: claude in orchard as orchard (checking the role rule)")
        threading.Timer(0.2, gate.set).start()
        self.press(starter, ENTER)
        self.assertEqual(self.started(starter), [f"start orchard --tool claude --role worker|{self.workspace / 'orchard'}"])


class Errors(Workspace):
    def assert_refused(self, starter: watch.Starter, told: str, sessions: list[Session] | None = None) -> None:
        self.assertEqual(self.said(starter), f"cannot start: {told}")
        self.assertIn("cannot start:", self.shown(starter))
        self.press(starter, ENTER, sessions=sessions)
        self.assertIsNotNone(starter.panel)
        self.assertEqual(self.started(starter), [])

    def test_a_taken_name_is_refused_before_the_start(self):
        starter = self.starter()
        sessions = [live("plum")]
        self.press(starter, "s", TAB, TAB, *([ERASE] * 7), *"plum", sessions=sessions)
        self.assert_refused(starter, "the name plum is taken by a live session; type another", sessions)

    def test_a_missing_folder_is_refused_before_the_start(self):
        starter = self.starter()
        self.press(starter, "s", near="gone")
        self.assert_refused(starter, "the folder gone does not exist")

    def test_a_tool_that_is_not_installed_is_refused_before_the_start(self):
        starter = watch.Starter(self.workspace, opening.Opener(), installed(), allowed)
        self.press(starter, "s")
        self.assert_refused(starter, "claude is not installed: no claude on PATH")

    def test_esc_closes_the_panel_and_changes_nothing(self):
        starter = self.starter()
        starter.told = "earlier"
        before = sorted(Path(tempfile.gettempdir()).glob("steerly-start-*"))
        self.press(starter, "s", CTRL_R, TAB, TAB, TAB, *"hi", TAB, TAB, *"rec-1", ESC)
        self.assertIsNone(starter.panel)
        self.assertEqual(starter.mode, "")
        self.assertEqual(self.started(starter), [])
        self.assertEqual(sorted(Path(tempfile.gettempdir()).glob("steerly-start-*")), before)
        self.assertEqual(starter.box(80, 24), [])


class Drawn(Workspace):
    def table(self, columns: int, rows: int) -> list[cockpit.Line]:
        return [cockpit.Line(cockpit.clip(f"  {number} ● works  名前の長いセッション-{number}  claude  doing things", columns), "", ((2, 4, cockpit.GREEN),)) for number in range(rows)]

    def test_the_panel_at_80_columns_is_60_wide_centred_and_keeps_every_line_in_the_width(self):
        starter = self.starter()
        self.press(starter, "s", "r")
        box = starter.box(80, 22)
        self.assertEqual({cockpit.width_of(line.text) for line in box}, {60})
        shown = start_panel.over(self.table(80, 22), box, 80, 22)
        self.assertEqual(len(shown), 22)
        for line in shown:
            self.assertLessEqual(cockpit.width_of(line.text), 80)
            self.assertEqual(sorted(line.marks), list(line.marks))
            self.assertTrue(all(0 <= start <= end <= len(line.text) for start, end, _ in line.marks), line)
        top = next(number for number, line in enumerate(shown) if "New session" in line.text)
        self.assertEqual(cockpit.width_of(shown[top].text[: shown[top].text.index("╭")]), 10)

    def test_the_panel_is_readable_under_no_color(self):
        starter = self.starter()
        self.press(starter, "s", near="gone")
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            colour = cockpit.coloured()
        self.assertFalse(colour)
        painted = [cockpit.painted(line, 80, colour) for line in start_panel.over(self.table(80, 24), starter.box(80, 24), 80, 24)]
        self.assertFalse(any("\x1b" in line for line in painted))
        text = "\n".join(painted)
        for told in ("▶ Folder", "‹ gone ›", "cannot start: the folder gone does not exist", "[Enter] start", "[Esc] cancel"):
            self.assertIn(told, text)

    def test_a_short_screen_drops_the_blank_lines_first(self):
        starter = self.starter()
        self.press(starter, "s")
        box = [line.text for line in starter.box(80, 10)]
        self.assertEqual(len(box), 10)
        self.assertIn("will run:", "\n".join(box))
        self.assertIn("[Enter] start", "\n".join(box))


class Bottom(Workspace):
    def test_the_bottom_line_holds_only_warnings_while_the_panel_is_open(self):
        starter = self.starter()
        self.press(starter, "s")
        self.assertEqual(watch._bottom(starter, watch.COMMON_KEYS, 80, 24), [])
        self.assertEqual(watch._bottom(starter, watch.COMMON_KEYS, 80, 24, "! notice")[0].text.strip(), "! notice")


class Stop(Workspace):
    def test_x_asks_in_one_line_and_y_runs_steer_stop(self):
        starter = self.starter()
        starter.ask_stop(live("plum"))
        self.assertEqual([line.text.strip() for line in watch._bottom(starter, watch.COMMON_KEYS, 80, 24)], ["stop plum? y/n"])
        self.assertEqual(watch._bottom(starter, watch.COMMON_KEYS, 80, 24)[0].style, cockpit.NEEDS_YOU)
        self.press(starter, "y")
        self.assertIsNone(starter.stopping)
        self.assertEqual(self.started(starter), [f"stop plum --tool claude|{self.workspace}"])
        self.assertEqual(starter.told, "STARTED stop plum --tool claude")

    def test_any_other_key_keeps_the_session(self):
        for key in ("n", ESC, "x", ENTER):
            with self.subTest(key=key):
                starter = self.starter()
                starter.ask_stop(live("plum"))
                self.press(starter, key)
                self.assertEqual(starter.mode, "")
                self.assertEqual(self.started(starter), [])

    def test_the_overseer_and_the_orchestrator_stop_with_the_same_y(self):
        for name in ("Overseer", "Orchestrator"):
            with self.subTest(name=name):
                (self.root / "started").unlink(missing_ok=True)
                starter = self.starter()
                starter.ask_stop(live(name, "claude"))
                self.assertEqual(starter.asked(), f"stop {name}? y/n")
                self.press(starter, "y")
                self.assertEqual(self.started(starter), [f"stop {name} --tool claude|{self.workspace}"])

    def test_a_name_that_steer_stop_cannot_take_is_refused_with_the_way_to_stop_it(self):
        for session, told in (
            (Session(Group.IDLE, "claude", "lime with spaces", "work", "", None, id="id-1", attach_id="bg1"), "lime with spaces cannot be stopped by name; run: claude stop bg1"),
            (live("plum"), "two live sessions have the name plum; run: claude stop bg2"),
        ):
            with self.subTest(name=session.name):
                starter = self.starter()
                twin = Session(Group.IDLE, "claude", "plum", "work", "", None, id="id-2", attach_id="bg2")
                starter.sessions = [session, twin] if session.name == "plum" else [session]
                starter.ask_stop(twin if session.name == "plum" else session)
                self.assertIsNone(starter.stopping)
                self.assertEqual(starter.told, told)

    def test_codex_stops_by_its_thread_and_copilot_by_its_name(self):
        thread = "019b0d6e-5a1f-7c11-9b8e-0a6c2b9e1f31"
        for session, target in ((Session(Group.IDLE, "codex", "fix the tests", "work", "", None, id=thread), thread), (live("pear", "copilot"), "pear")):
            with self.subTest(tool=session.tool):
                (self.root / "started").unlink(missing_ok=True)
                starter = self.starter()
                starter.sessions = [session]
                starter.ask_stop(session)
                self.press(starter, "y", sessions=[session])
                self.assertEqual(self.started(starter), [f"stop {target} --tool {session.tool}|{self.workspace}"])

    def test_a_stopped_name_is_forgotten_once_its_session_is_gone(self):
        starter = self.starter()
        starter.ask_stop(live("plum"))
        self.press(starter, "y", sessions=[live("plum")])
        self.started(starter)
        self.assertIn("plum", starter.stopped)
        starter.tidy([])
        self.assertNotIn("plum", starter.stopped)

    def test_an_ended_row_is_not_asked_about(self):
        starter = self.starter()
        starter.ask_stop(ended("plum"))
        self.assertIsNone(starter.stopping)
        self.assertEqual(starter.told, "plum has ended already")

    def test_a_waiting_prompt_belongs_to_its_tool_and_name(self):
        hosting = mock.Mock()
        hosting.windows.return_value = []
        hosting.open.return_value = "@7"
        starter = watch.Starter(self.workspace, opening.Opener(hosting), installed("claude", "codex"), allowed)
        self.press(starter, "s", TAB, RIGHT, TAB, *"hello", ENTER)
        prompt = Path(hosting.open.call_args.args[1][-1])
        self.assertTrue(prompt.exists())
        starter.tidy([live("orchard", "claude")])
        self.assertTrue(prompt.exists())
        starter.forget()
        self.assertFalse(prompt.exists())


class Detached(unittest.TestCase):
    def test_a_window_that_closes_while_its_session_runs_is_named_once_after_the_next_read(self):
        hosting = mock.Mock()
        window = watch.engine.Window(watch.engine.Handle("@3"), "plum", False, None, None, "claude:name:plum")
        hosting.windows.return_value = [window]
        opener = opening.Opener(hosting)
        plum = live("plum")
        opener.know([plum])
        opener.refresh()
        self.assertEqual(opener.detached([plum], time.monotonic()), [])
        hosting.windows.return_value = []
        opener.read_at = None
        opener.refresh()
        closed = time.monotonic()
        self.assertEqual(opener.detached([plum], closed - 1), [])
        self.assertEqual(opener.detached([plum], closed + 1), [plum])
        self.assertEqual(opener.detached([plum], closed + 2), [])

    def test_a_window_of_a_stopped_session_is_not_named(self):
        hosting = mock.Mock()
        hosting.windows.return_value = [watch.engine.Window(watch.engine.Handle("@3"), "plum", False, None, None, "claude:name:plum")]
        opener = opening.Opener(hosting)
        opener.know([live("plum")])
        opener.refresh()
        hosting.windows.return_value = []
        opener.read_at = None
        opener.refresh()
        self.assertEqual(opener.detached([ended("plum")], time.monotonic() + 1), [])


if __name__ == "__main__":
    unittest.main()
