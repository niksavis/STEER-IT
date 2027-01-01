import os
import shlex
import subprocess
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import cells, cockpit, codex, engine, live as lanes, mouse, needs, opening, openings, person_page, privacy, role, role_choice, start_panel, watch
from steer_it.session import Group, Kind, Session, SourceError

LIMIT = 10
UP, DOWN, LEFT, RIGHT = "\x1b[A", "\x1b[B", "\x1b[D", "\x1b[C"
TAB, BACK_TAB, ENTER, ESC, ERASE = "\t", "\x1b[Z", "\r", "\x1b", "\x7f"
CTRL_R, CLEAR = "\x12", "\x15"


def installed(*tools: str):
    return lambda tool: f"/usr/bin/{tool}" if tool in tools else None


def allowed(tool: str, kind: str, folder: Path) -> start_panel.Verdict:
    return start_panel.Verdict()


def live(name: str, tool: str = "claude") -> Session:
    return Session(Group.IDLE, tool, name, "work", "", None, id=f"id-{name}")


def ended(name: str) -> Session:
    return Session(Group.STOPPED, "claude", name, "work", "", None, id=f"old-{name}")


def body(screen: list[cockpit.Line], title: str) -> list[cockpit.Line]:
    start = next(place for place, line in enumerate(screen) if line.text[:3] in ("── ", "┌─ ") and line.text[3:].startswith(f"{title} "))
    return [replace(line, text=line.text.strip("│")) for line in screen[start:]]


THREE = [live("fig"), live("kiwi"), live("lime")]


class Workspace(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory(prefix="panel-")
        self.addCleanup(made.cleanup)
        self.root = Path(made.name).resolve()
        runtime = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.root), "XDG_STATE_HOME": str(self.root / "state")})
        runtime.start()
        self.addCleanup(runtime.stop)
        self.workspace = self.root / "work"
        (self.workspace / ".steer-it").mkdir(parents=True)
        projects = "".join(f'[[project]]\npath = "{name}"\n' for name in ("orchard", "plum", "gone"))
        (self.workspace / ".steer-it" / "workspace.toml").write_text(projects)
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
            self.checked(starter)

    def checked(self, starter: watch.Starter) -> None:
        panel = starter.panel
        if panel is not None:
            panel.plan(starter.taken())
            for thread in list(panel.checks.running.values()):
                thread.join(LIMIT)
        starter.poll()

    def answer(self, starter: watch.Starter, key: str, *sessions: Session) -> None:
        starter.seen()
        with mock.patch.object(watch.time, "monotonic", return_value=time.monotonic() + 1), mock.patch.object(starter, "pressed_at", side_effect=lambda: watch.time.monotonic()):
            self.press(starter, key, sessions=list(sessions))

    def started(self, starter: watch.Starter) -> list[str]:
        if starter.running is not None:
            starter.running.join(LIMIT)
        place = self.root / "started"
        return place.read_text().splitlines() if place.exists() else []

    def shown(self, starter: watch.Starter, columns: int = 100, rows: int = 30, sessions: list[Session] | None = None) -> str:
        self.checked(starter)
        return "\n".join(line.text for line in self.screen(starter, columns, rows, sessions))

    def screen(self, starter: watch.Starter, columns: int = 100, rows: int = 30, sessions: list[Session] | None = None, notice: str = "") -> list[cockpit.Line]:
        listed = sessions or []
        view = cockpit.View()
        view.update(listed, cockpit.identities(listed), lambda session: session.folder, lambda session: {}, lambda session: [])
        opened, bar = watch._opened(starter, view, view.selected(), person_page.Tasks(), openings.Goals(), mock.Mock(), mock.Mock(), [], columns, False, False, False, starter.opener, mouse.Mouse())
        return watch._picture(view, [], columns, rows, watch._bottom(bar, columns, notice), lanes.Feed(time.time()), needs.visible(starter.told), opened).lines

    def said(self, starter: watch.Starter) -> str:
        self.assertIsNotNone(starter.panel)
        self.checked(starter)
        return starter.panel.plan(starter.taken()).said() if starter.panel else ""


class Opens(Workspace):
    def test_s_opens_a_new_session_panel_with_each_field_on_its_own_line(self):
        starter = self.starter()
        self.press(starter, "s", near="plum")
        lines = [line.text for line in body(self.screen(starter), "NEW SESSION")]
        self.assertIn("[Esc] close, nothing starts", lines[0])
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
    def test_claude_and_copilot_model_and_effort_go_to_the_hosted_tab(self):
        for tool, model, effort in (("claude", "sonnet", "low"), ("copilot", "auto", "none")):
            with self.subTest(tool=tool):
                hosting = mock.Mock()
                hosting.windows.return_value = []
                starter = watch.Starter(self.workspace, opening.Opener(hosting), installed(tool), allowed)
                self.press(starter, "s", TAB, TAB, TAB, TAB, RIGHT, TAB, DOWN)
                self.assertRegex(self.shown(starter), rf"► Effort +{effort}\b")
                self.press(starter, ENTER)
                _, argv, *_ = hosting.open.call_args.args
                self.assertEqual(argv[-4:], ["--model", model, "--effort", effort])

    def test_full_access_is_a_choice_that_the_panel_names_before_the_start(self):
        for tool, limited in (("codex", "asks for the rest"), ("copilot", "asks before it changes anything")):
            with self.subTest(tool=tool):
                hosting = mock.Mock()
                hosting.windows.return_value = []
                starter = watch.Starter(self.workspace, opening.Opener(hosting), installed(tool), allowed)
                self.press(starter, "s")
                self.assertIn(limited, self.shown(starter))
                self.assertNotIn("FULL ACCESS", self.shown(starter))
                self.press(starter, BACK_TAB, RIGHT)
                self.assertIn("full: runs all without asking", self.shown(starter))
                self.assertIn("FULL ACCESS", self.shown(starter))
                self.press(starter, ENTER)
                _, argv, *_ = hosting.open.call_args.args
                self.assertEqual(argv[-1], "--full-access")
        plan = start_panel.Plan("codex", self.workspace, "orchard", "", "worker", "", "", pending=True, starting=True, full=True)
        self.assertIn("starts with FULL ACCESS", plan.said())
        starter = self.starter("claude")
        self.press(starter, "s", BACK_TAB)
        self.assertIn("set in Claude Code", self.shown(starter))
        self.assertEqual(starter.panel.focus, start_panel.EFFORT)

    def test_a_tool_change_clears_a_typed_model_and_effort(self):
        panel = start_panel.Panel(self.workspace, ["orchard"], which=installed("claude", "copilot"), rule=allowed)
        for key in (TAB, TAB, TAB, TAB, *"custom-1", TAB, LEFT):
            panel.press(key)
        self.assertEqual((panel.model, panel.effort), ("custom-1", "max"))
        for key in (BACK_TAB, BACK_TAB, BACK_TAB, BACK_TAB, DOWN):
            panel.press(key)
        plan = panel.plan(set())
        self.assertEqual((plan.tool, plan.model, plan.effort), ("copilot", "", ""))


    def test_codex_model_and_effort_follow_the_selected_model(self):
        home = self.root / "codex"
        home.mkdir()
        (home / "models_cache.json").write_text(
            '{"models":[{"slug":"hidden","visibility":"hide","supported_reasoning_levels":[]},'
            '{"slug":"first","visibility":"list","supported_reasoning_levels":[{"effort":"high"}]},'
            '{"slug":"second","visibility":"list","supported_reasoning_levels":[{"effort":"low"}]}]}'
        )
        hosting = mock.Mock()
        hosting.windows.return_value = []
        starter = watch.Starter(self.workspace, opening.Opener(hosting), installed("claude", "codex"), allowed)
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
            self.press(starter, "s", RIGHT, TAB, DOWN, TAB, TAB, TAB, RIGHT, TAB, DOWN)
            self.assertRegex(self.shown(starter), r"► Effort +high\b")
            self.press(starter, BACK_TAB, DOWN, TAB)
            self.assertRegex(self.shown(starter), r"► Effort +default\b")
            self.press(starter, RIGHT, ENTER)
        name, argv, *_ = hosting.open.call_args.args
        self.assertEqual(name, "codex plum")
        self.assertEqual(argv[-4:], ["--model", "second", "--effort", "low"])

    def test_a_deeply_nested_catalog_allows_typing_as_a_missing_one_does(self):
        (self.root / "models_cache.json").write_text('{"models": ' + "[" * 200_000)
        self.test_a_missing_catalog_allows_typing_and_switching_tools_drops_codex_options()

    def test_a_missing_catalog_allows_typing_and_switching_tools_drops_codex_options(self):
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(self.root)}):
            panel = start_panel.Panel(self.workspace, ["orchard"], which=installed("claude", "codex"), rule=allowed)
            for key in ("", TAB, RIGHT, TAB, TAB, TAB, *"custom-1", TAB, RIGHT):
                panel.press(key)
            plan = panel.plan(set())
            self.assertEqual((plan.model, plan.effort), ("custom-1", "low"))
            for key in (BACK_TAB, BACK_TAB, BACK_TAB, BACK_TAB, LEFT):
                panel.press(key)
            plan = panel.plan(set())
            self.assertEqual((plan.tool, plan.model, plan.effort), ("claude", "", ""))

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

    def test_left_and_right_pick_among_the_installed_tools_and_the_terminal_only(self):
        starter = self.starter("claude", "copilot")
        self.press(starter, "s", TAB, RIGHT)
        self.assertEqual(self.said(starter), "cannot start: copilot needs a tab: run steer without --plain, with tmux 3.2 or later")
        self.press(starter, ENTER)
        self.assertEqual(self.started(starter), [])
        self.press(starter, RIGHT)
        self.assertIn("terminal", self.said(starter))
        self.press(starter, RIGHT)
        self.assertEqual(self.said(starter), "will run: claude in orchard as orchard")
        self.press(starter, LEFT, LEFT)
        self.assertIn("copilot", self.said(starter))

    def test_codex_in_host_mode_starts_without_a_name(self):
        hosting = mock.Mock()
        hosting.windows.return_value = []
        hosting.open.return_value = "@7"
        starter = watch.Starter(self.workspace, opening.Opener(hosting), installed("claude", "codex"), allowed)
        self.press(starter, "s", TAB, RIGHT)
        self.assertEqual(self.said(starter), "will run: codex in orchard as codex orchard")
        self.press(starter, ENTER)
        name, argv, _, key, place = hosting.open.call_args.args
        self.assertEqual(argv[1:], ["start", "--tool", "codex", "--role", "worker"])
        self.assertEqual((name, key), ("codex orchard", opening.codex_key(self.workspace / "orchard")))
        self.assertEqual(place, self.workspace / "orchard")
        hosting.show.assert_called_once_with("@7")

    def test_a_codex_session_gets_the_name_that_the_person_types_and_codex_gets_none(self):
        hosting = mock.Mock()
        hosting.windows.return_value = []
        hosting.open.return_value = "@7"
        starter = watch.Starter(self.workspace, opening.Opener(hosting), installed("claude", "codex"), allowed)
        self.press(starter, "s", TAB, RIGHT, TAB, *"pear")
        self.assertEqual(self.said(starter), "will run: codex in orchard as pear")
        self.press(starter, ENTER)
        name, argv, *_ = hosting.open.call_args.args
        self.assertEqual((name, argv[1:]), ("pear", ["start", "--tool", "codex", "--role", "worker"]))

    def test_a_codex_session_gets_a_free_name_and_no_name_of_an_open_tab(self):
        hosting = mock.Mock()
        hosting.open.return_value = "@7"
        hosting.windows.return_value = [engine.Window(f"@{number}", name, False, None, None, key=f"codex:entry:0:{number}") for number, name in enumerate(("codex orchard", "pear"), 1)]
        opener = opening.Opener(hosting)
        opener.windows = {window.handle: window for window in hosting.windows.return_value}
        starter = watch.Starter(self.workspace, opener, installed("claude", "codex"), allowed)
        self.press(starter, "s", TAB, RIGHT)
        self.assertEqual(self.said(starter), "will run: codex in orchard as codex orchard 2")
        self.press(starter, TAB, *"pear")
        self.assertEqual(self.said(starter), "cannot start: the name pear is taken by a live session; type another")
        self.press(starter, CLEAR, ENTER)
        self.assertEqual(hosting.open.call_args.args[0], "codex orchard 2")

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
        self.assertEqual(self.said(starter), "will run: claude in work as Overseer, role overseer; saves these choices for the next start")
        self.press(starter, ENTER)
        self.assertEqual(self.started(starter), [f"start Overseer --tool claude --role overseer --save|{self.workspace}"])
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

    def test_a_folder_outside_a_workspace_names_the_command_that_makes_one(self):
        starter = self.starter()
        self.press(starter, "s", *str(self.root))
        self.assertTrue(self.said(starter).endswith(" is not inside a STEER-IT workspace. Choose one that is, or make one with: steer setup FOLDER"), self.said(starter))
        shown = " ".join("\n".join(line.text.strip("│ ") for line in self.screen(starter, 80, 24, [])).split())
        self.assertIn("steer setup FOLDER", shown)

    def test_a_start_without_a_workspace_names_the_command_that_makes_one(self):
        starter = watch.Starter(self.root, opening.Opener(), installed("claude"), allowed)
        self.press(starter, "s")
        self.assertIsNone(starter.panel)
        starter.fade(80, 100.0)
        shown = " ".join("\n".join(line.text.strip("│ ") for line in self.screen(starter, 80, 24, [])).split())
        self.assertIn("Make one with: steer setup FOLDER", shown)


class Reach(Workspace):
    def test_the_page_says_which_sessions_other_sessions_can_reach_and_start(self):
        for tool, role, told in (
            ("claude", start_panel.WORKER, start_panel.WOKEN),
            ("claude", start_panel.ORCHESTRATOR, start_panel.WOKEN),
            ("claude", start_panel.OVERSEER, start_panel.ALONE),
            ("codex", start_panel.WORKER, start_panel.ALONE),
            ("codex", start_panel.ORCHESTRATOR, start_panel.ALONE),
            ("copilot", start_panel.WORKER, start_panel.WRITTEN_TO),
            ("copilot", start_panel.OVERSEER, start_panel.WRITTEN_TO),
        ):
            with self.subTest(tool=tool, role=role):
                starter = watch.Starter(self.workspace, opening.Opener(mock.Mock(**{"windows.return_value": []})), installed(tool), allowed)
                self.press(starter, "s")
                starter.panel._take_role(start_panel.ROLES.index(role))
                for extra in (False, True):
                    starter.panel.extra = extra
                    text = self.shown(starter, 80, 24, THREE)
                    self.assertEqual([line for line in (start_panel.WOKEN, start_panel.ALONE, start_panel.WRITTEN_TO) if line in text], [told])

    def test_the_line_below_a_field_is_a_whole_sentence_when_only_one_line_fits(self):
        starter = self.starter()
        self.press(starter, "s")
        starter.panel.extra = True
        starter.panel._take_role(start_panel.ROLES.index(start_panel.WORKER))
        for field in starter.panel._rows():
            with self.subTest(field):
                starter.panel.focus = field
                shown = self.shown(starter, 80, 24, THREE)
                self.assertIn(start_panel.HINTS[field].partition(". ")[0].removesuffix(".") + ".", [line.strip("│ ") for line in shown.splitlines()])

    def test_a_page_that_starts_no_session_says_nothing_about_messages(self):
        starter = self.starter()
        self.press(starter, "s", near="gone")
        self.assertIn("cannot start", self.said(starter))
        self.assertNotIn("Other sessions", self.shown(starter, 80, 24))


class RoleChoices(Workspace):
    saved = {"tool": "codex", "model": "made-up", "effort": "high", "autocompact": "200k", "message": "water\nthe trees"}

    def hosted(self, *tools: str) -> tuple[watch.Starter, mock.Mock]:
        hosting = mock.Mock()
        hosting.windows.return_value = []
        return watch.Starter(self.workspace, opening.Opener(hosting), installed(*(tools or start_panel.TOOLS)), allowed), hosting

    def opened(self, hosting: mock.Mock) -> tuple[str, list[str], str, str]:
        name, argv, _, key, _ = hosting.open.call_args.args
        given = argv[1:]
        message = ""
        if "--prompt" in given:
            place = given.index("--prompt")
            message = Path(given[place + 1]).read_text()
            del given[place : place + 2]
        return name, given, key, message

    def test_each_role_starts_with_its_five_saved_choices_and_saves_them(self):
        for kind, name in (("orchestrator", "Orchestrator"), ("overseer", "Overseer")):
            for tool in start_panel.TOOLS:
                with self.subTest(kind=kind, tool=tool):
                    size = "" if tool == "copilot" else "200k"
                    role_choice.save(kind, {**self.saved, "tool": tool, "autocompact": size})
                    starter, hosting = self.hosted()
                    starter.open_role(kind)
                    shown = self.shown(starter)
                    for value in (tool, "made-up", "high", "water the trees", size or "Copilot has no such setting", f"{name} (fixed for this role)"):
                        self.assertIn(value, shown)
                    self.press(starter, ENTER)
                    size_given = ["--autocompact", size] if size else []
                    expected = ["start", name, "--tool", tool, "--role", kind, "--model", "made-up", "--effort", "high", *size_given, "--save"]
                    self.assertEqual(self.opened(hosting), (name, expected, opening.codex_key(self.workspace) if tool == "codex" else f"{tool}:name:{name}", "water\nthe trees\n"))

    def test_the_five_choices_can_be_made_in_the_panel(self):
        starter, hosting = self.hosted("claude", "codex")
        self.press(starter, "s", CTRL_R, TAB, TAB, TAB, TAB, LEFT)
        self.press(starter, TAB, TAB, RIGHT, TAB, RIGHT, TAB, *"2x50k", TAB, TAB, *"hello")
        self.assertRegex(self.shown(starter), r"Compact at +250k")
        self.press(starter, ENTER)
        model, effort = start_panel.Panel(self.workspace, []).models[0], start_panel.claude.EFFORTS[0]
        expected = ["start", "Orchestrator", "--tool", "claude", "--role", "orchestrator", "--model", model, "--effort", effort, "--autocompact", "250k", "--save"]
        self.assertEqual(self.opened(hosting)[1::2], (expected, "hello\n"))

    def test_a_wrong_size_is_named_and_starts_nothing(self):
        starter, hosting = self.hosted("claude")
        starter.open_role("orchestrator")
        self.press(starter, BACK_TAB, *"5")
        self.assertEqual(starter.panel.focus, start_panel.COMPACT)
        self.assertEqual(self.said(starter), "cannot start: 5 is no size; type a number of tokens from 100k to 10M, such as 200k")
        self.press(starter, ENTER)
        hosting.open.assert_not_called()

    def test_a_worker_gets_no_size_and_no_choice_of_a_role(self):
        role_choice.save("overseer", self.saved)
        starter, hosting = self.hosted()
        self.press(starter, "s", CTRL_R, TAB, TAB, TAB, *"dig", TAB, RIGHT)
        self.assertIn("water the trees", self.shown(starter))
        self.assertIn("saves these choices for the next start", self.said(starter))
        self.press(starter, LEFT)
        self.assertNotIn("Compact at", self.shown(starter))
        self.press(starter, ENTER)
        self.assertEqual(self.opened(hosting)[1::2], (["start", "orchard", "--tool", "claude", "--role", "worker"], "dig\n"))

    def test_a_start_with_a_record_neither_saves_nor_takes_a_saved_choice(self):
        role_choice.save("overseer", {"tool": "claude", "model": "made-up"})
        starter, hosting = self.hosted("claude")
        starter.open_role("overseer")
        self.press(starter, TAB, TAB, TAB, *"plum-1", TAB, CLEAR)
        self.assertIn("a start with a record saves no choices", self.said(starter))
        self.press(starter, ENTER)
        _, given, _, message = self.opened(hosting)
        self.assertEqual(given, ["start", "Overseer", "--tool", "claude", "--role", "overseer", "--unsaved"])
        self.assertIn("plum-1", message)

    def test_a_saved_tool_that_is_not_installed_leaves_the_tool_of_the_panel(self):
        role_choice.save("orchestrator", self.saved)
        starter, _ = self.hosted("claude")
        starter.open_role("orchestrator")
        panel = starter.panel
        self.assertEqual((panel.tools[panel.tool], panel.model, panel.effort, panel.autocompact, panel.message), ("claude", "", "", "", "water\nthe trees"))

    def test_no_choice_of_one_role_reaches_the_other(self):
        role_choice.save("overseer", self.saved)
        for orchestrator in (None, {"tool": "copilot", "model": "mine"}):
            if orchestrator:
                role_choice.save("orchestrator", orchestrator)
            with self.subTest(orchestrator=orchestrator):
                starter, hosting = self.hosted()
                self.press(starter, "s", CTRL_R, TAB, TAB, TAB, TAB, RIGHT)
                self.assertIn("water the trees", self.shown(starter))
                self.press(starter, RIGHT, ENTER)
                _, given, _, message = self.opened(hosting)
                own = ["--tool", "copilot", "--role", "orchestrator", "--model", "mine"] if orchestrator else ["--tool", "claude", "--role", "orchestrator"]
                self.assertEqual((given, message), (["start", "Orchestrator", *own, "--save"], ""))

    def test_each_model_name_that_can_be_saved_can_be_typed_and_started(self):
        for tool, model in (("claude", "opus[1m]"), ("copilot", "openai/gpt"), ("codex", "made-up.1")):
            for keys in ((), (CLEAR, *model)):
                with self.subTest(tool=tool, typed=bool(keys)):
                    role_choice.save("orchestrator", {"tool": tool, "model": model})
                    starter, hosting = self.hosted()
                    starter.open_role("orchestrator")
                    while starter.panel.focus != start_panel.MODEL:
                        self.press(starter, TAB)
                    self.press(starter, *keys, ENTER)
                    self.assertIn(model, self.opened(hosting)[1])
        panel = start_panel.Panel(self.workspace, ["orchard"], which=installed("codex"), rule=allowed)
        panel.model = "a/b"
        self.assertIn("codex takes no model name a/b", panel.plan(set()).said())

    def test_a_role_that_runs_in_a_codex_window_gets_no_second_one(self):
        for kind, name in (("overseer", "Overseer"), ("orchestrator", "Orchestrator")):
            for over, told in ((False, f"an {name} is live, so the cockpit starts no second one"), (True, "will run")):
                with self.subTest(kind=kind, over=over):
                    starter, _ = self.hosted("codex")
                    window = mock.Mock(key="", ended=over)
                    window.name = name
                    starter.opener.windows = {"@1": window}
                    starter.open_role(kind)
                    self.assertIn(told, self.said(starter))

    def test_the_size_goes_with_a_tool_change_and_copilot_takes_none(self):
        role_choice.save("orchestrator", {**self.saved, "tool": "claude"})
        starter, hosting = self.hosted("claude", "copilot")
        starter.open_role("orchestrator")
        self.press(starter, RIGHT)
        self.assertNotIn(start_panel.COMPACT, starter.panel.fields())
        self.press(starter, ENTER)
        self.assertNotIn("--autocompact", self.opened(hosting)[1])

    def test_a_size_can_be_pasted(self):
        starter, hosting = self.hosted("claude")
        starter.open_role("orchestrator")
        self.press(starter, BACK_TAB, f"{start_panel.PASTED}300k", ENTER)
        self.assertIn("300k", self.opened(hosting)[1])

    def test_a_saved_message_does_not_grow_with_each_start(self):
        role_choice.save("orchestrator", {"message": "water\n"})
        starter, hosting = self.hosted("claude")
        starter.open_role("orchestrator")
        self.press(starter, ENTER)
        self.assertEqual(self.opened(hosting)[3], "water\n")

    def test_a_size_that_nobody_chose_leaves_a_small_window_first(self):
        starter, _ = self.hosted("claude")
        starter.open_role("orchestrator")
        shown = self.shown(starter, 100, 13)
        self.assertNotIn("Compact at", shown)
        self.assertIn("First message", shown)
        starter.panel.autocompact = "200k"
        self.assertIn("200k", self.shown(starter, 100, 13))

    def test_the_choices_fit_in_a_small_window(self):
        role_choice.save("orchestrator", self.saved)
        starter, _ = self.hosted()
        starter.open_role("orchestrator")
        for columns, rows in ((40, 24), (60, 16), (100, 12), (30, 8)):
            with self.subTest(columns=columns, rows=rows):
                self.checked(starter)
                lines = self.screen(starter, columns, rows, THREE)
                self.assertEqual(len(lines), rows)
                self.assertLessEqual(max(cockpit.width_of(line.text) for line in lines), columns)
                self.assertIn("► Tool", "\n".join(line.text for line in lines))


class RoleRule(Workspace):
    worker = Session(Group.IDLE, "claude", "orchard-1", "orchard", "", None, id="id-w", attach_id="bg9")

    def held(self, tool: str, kind: str, folder: Path) -> start_panel.Verdict:
        return start_panel.Verdict("", (self.worker,)) if kind == "worker" else start_panel.Verdict()

    def test_a_folder_with_a_live_worker_offers_that_worker_and_enter_shows_it(self):
        listed = Session(Group.IDLE, "claude", "orchard-1", "orchard", "as the cockpit lists it", None, id="id-w", attach_id="bg9")
        starter = self.starter(rule=self.held)
        self.press(starter, "s", sessions=[listed])
        self.assertEqual(self.said(starter), "Enter opens orchard-1, the worker of orchard. A folder has one worker at a time: for a new session choose another folder, or Ctrl+R for another role")
        self.assertIn("[Enter] open the worker", self.shown(starter))
        self.press(starter, ENTER, sessions=[listed])
        self.assertIsNone(starter.panel)
        self.assertIs(starter.take_showing(), listed)
        self.assertIsNone(starter.take_showing())
        self.assertEqual(self.started(starter), [])

    def test_the_panel_names_a_hidden_worker_only_where_the_terminal_shows_it(self):
        hidden = {name: value for name, value in os.environ.items() if name not in privacy.MULTIPLEXER_VARIABLES} | {"TERM": "xterm-256color"}
        for tool in ("codex", "copilot"):
            worker = Session(Group.IDLE, tool, "secret-pear", "secret-orchard", "", None, id="secret-1")
            for environment, named in ((hidden, "secret-pear"), (hidden | {"HERDR_ENV": "1"}, f"a {tool} session (name {privacy.NOT_HERE})")):
                with self.subTest(tool=tool, named=named), mock.patch.dict(os.environ, environment, clear=True), mock.patch("sys.stdout.isatty", return_value=True):
                    starter = self.starter(rule=lambda *_, worker=worker: start_panel.Verdict("", (worker,)))
                    self.press(starter, "s")
                    self.assertEqual(self.said(starter), f"Enter opens {named}, the worker of orchard. A folder has one worker at a time: for a new session choose another folder, or Ctrl+R for another role")
                    if named != "secret-pear":
                        self.assertNotIn("secret", self.shown(starter))

    def test_a_result_that_comes_after_the_text_was_hidden_names_no_session(self):
        starter = self.starter()
        with mock.patch.object(starter, "_call", side_effect=lambda *_: (starter.hide(), (3, "stopped secret-pear"))[1]):
            starter._start(["steer", "stop", "secret-pear"], None, self.root)
        self.assertEqual(starter.told, "the command ended with exit code 3; its text is hidden now")
        with mock.patch.object(starter, "_call", return_value=(0, "stopped pear")):
            starter._start(["steer", "stop", "pear"], None, self.root)
        self.assertEqual(starter.told, "stopped pear")

    def test_a_start_of_the_cockpit_carries_its_mark(self):
        steer = self.bin / "steer"
        steer.write_text(f'#!/bin/sh\necho "MARK ${engine.FROM_COCKPIT}"\n')
        starter = self.starter()
        self.assertEqual(starter._call([str(steer)], self.root), (0, "MARK 1\n"))
        hosting = mock.Mock()
        hosting.windows.return_value = []
        opening.Opener(hosting).start("claude", "plum", ["steer"], self.root)
        self.assertEqual(hosting.open.call_args.args[2], {engine.HOSTED: "1", engine.FROM_COCKPIT: "1"})

    def test_another_role_starts_where_a_worker_runs(self):
        starter = self.starter(rule=self.held)
        self.press(starter, "s", CTRL_R, TAB, TAB, TAB, TAB, RIGHT)
        self.assertEqual(self.said(starter), "will run: claude in work as Overseer, role overseer; saves these choices for the next start")
        self.press(starter, ENTER)
        self.assertEqual(self.started(starter), [f"start Overseer --tool claude --role overseer --save|{self.workspace}"])

    def test_ctrl_r_shows_the_role_from_a_text_field(self):
        starter = self.starter()
        self.press(starter, "s", TAB, TAB)
        self.assertIn("[Ctrl+R] role and record", self.shown(starter))
        self.press(starter, CTRL_R)
        self.assertRegex(self.shown(starter), r"Role +worker")
        self.assertIn("[Ctrl+R] hide role and record", self.shown(starter))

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
                check.assert_called_once_with("copilot", "worker", None, None, cwd=folder, in_cockpit=True)

    def slow(self, verdict: start_panel.Verdict) -> tuple[threading.Event, start_panel.Rule]:
        gate = threading.Event()

        def rule(tool: str, kind: str, folder: Path) -> start_panel.Verdict:
            gate.wait(LIMIT)
            return verdict

        return gate, rule

    def pending(self, starter: watch.Starter, *keys: str) -> start_panel.Panel:
        starter.press("s", [], "")
        panel = starter.panel
        assert panel is not None
        for key in keys:
            began = time.monotonic()
            starter.press(key, [], "")
            self.assertLess(time.monotonic() - began, 1)
        return panel

    def finish(self, starter: watch.Starter, panel: start_panel.Panel, gate: threading.Event) -> None:
        gate.set()
        for thread in list(panel.checks.running.values()):
            thread.join(LIMIT)
        starter.poll()

    def test_enter_never_waits_for_the_role_check_and_starts_when_it_ends(self):
        gate, rule = self.slow(start_panel.Verdict())
        starter = self.starter(rule=rule)
        panel = self.pending(starter, ENTER)
        self.assertIs(starter.panel, panel)
        self.assertTrue(starter.take_acted())
        said = panel.plan(starter.taken()).said()
        self.assertEqual(said, "checking the role rule... claude starts in orchard as orchard when it ends; Esc cancels")
        self.assertIn("checking the role rule...", "\n".join(line.text for line in self.screen(starter)))
        starter.poll()
        self.assertEqual(self.started(starter), [])
        self.finish(starter, panel, gate)
        self.assertIsNone(starter.panel)
        self.assertEqual(self.started(starter), [f"start orchard --tool claude --role worker|{self.workspace / 'orchard'}"])

    def test_esc_cancels_a_start_that_waits_for_the_role_check(self):
        gate, rule = self.slow(start_panel.Verdict())
        starter = self.starter(rule=rule)
        panel = self.pending(starter, ENTER, ESC)
        self.assertIsNone(starter.panel)
        self.finish(starter, panel, gate)
        self.assertEqual(self.started(starter), [])

    def test_a_refusal_that_ends_the_check_keeps_the_panel_open(self):
        gate, rule = self.slow(start_panel.Verdict("no worker role file for claude in this repository"))
        starter = self.starter(rule=rule)
        panel = self.pending(starter, ENTER)
        self.finish(starter, panel, gate)
        self.assertIs(starter.panel, panel)
        self.assertEqual(panel.plan(starter.taken()).said(), "cannot start: no worker role file for claude in this repository")
        self.assertEqual(self.started(starter), [])

    def test_a_held_worker_found_after_enter_is_shown(self):
        worker = live("pear")
        gate, rule = self.slow(start_panel.Verdict("", (worker,)))
        starter = self.starter(rule=rule)
        panel = self.pending(starter, ENTER)
        starter.sessions = [worker]
        self.finish(starter, panel, gate)
        self.assertIsNone(starter.panel)
        self.assertEqual(starter.take_showing(), worker)
        self.assertEqual(self.started(starter), [])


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
        with mock.patch.object(watch.asked, "folder", return_value=self.root), mock.patch.object(watch.tempfile, "mkstemp") as made:
            self.press(starter, "s", CTRL_R, TAB, TAB, TAB, *"hi", TAB, TAB, *"rec-1", ESC)
        made.assert_not_called()
        self.assertIsNone(starter.panel)
        self.assertEqual(starter.mode, "")
        self.assertEqual(self.started(starter), [])
        self.assertEqual(starter.fill(80, 24), [])
        self.assertNotIn("NEW SESSION", self.shown(starter, 80, 24))

    def test_the_start_message_waits_in_the_hidden_folder_of_steer_it(self):
        hidden, open_place = self.root / "hidden", self.root / "open"
        hidden.mkdir()
        open_place.mkdir()
        for answer, place in (({"return_value": hidden}, hidden), ({"side_effect": KeyError("XDG_RUNTIME_DIR")}, open_place), ({"side_effect": PermissionError()}, open_place)):
            starter = self.starter()
            with self.subTest(place=place.name), mock.patch.object(watch.asked, "folder", **answer), mock.patch.object(tempfile, "tempdir", str(open_place)):
                self.press(starter, "s", CTRL_R, TAB, TAB, TAB, *"hi", ENTER)
                line = self.started(starter)[-1]
                self.assertEqual(Path(line.partition("--prompt ")[2].split("|")[0].split()[0]).parent, place)
                self.assertEqual((self.root / "prompt").read_text(), "hi\n")
                self.assertEqual(list(place.iterdir()), [])


class Drawn(Workspace):
    wide = [live(f"名前の長いセッション-{number}") for number in range(20)]

    def codex(self) -> watch.Starter:
        hosting = mock.Mock()
        hosting.windows.return_value = []
        return watch.Starter(self.workspace, opening.Opener(hosting), installed("codex"), allowed)

    def test_the_panel_opens_below_sessions_with_wide_names_and_keeps_every_line_in_the_width(self):
        starter = self.starter()
        self.press(starter, "s", "r")
        for columns, rows in ((80, 22), (140, 30)):
            with self.subTest(columns=columns, rows=rows):
                shown = self.screen(starter, columns, rows, self.wide)
                self.assertEqual(len(shown), rows)
                for line in shown:
                    self.assertLessEqual(cockpit.width_of(line.text), columns)
                    self.assertEqual(sorted(line.marks), list(line.marks))
                    self.assertTrue(all(0 <= start <= end <= len(line.text) for start, end, _ in line.marks), line)
                panel = body(shown, "NEW SESSION")
                self.assertIn("will run: claude in orchard as orchard", "\n".join(line.text for line in panel))
                above = "\n".join(line.text for line in shown[: -len(panel)])
                self.assertIn("20 idle", above)
                self.assertNotIn("NEW SESSION", above)

    def test_a_wide_window_lists_the_choices_of_the_field_beside_it_and_marks_the_chosen_one(self):
        starter = self.starter("claude", "copilot")
        self.press(starter, "s", TAB, TAB, TAB, TAB, TAB, RIGHT, RIGHT)
        text = self.shown(starter, 120, 30)
        first, second, *_ = start_panel.claude.EFFORTS
        self.assertRegex(text, rf"(?m)  {first} *│$")
        self.assertRegex(text, rf"(?m)► {second} *│$")
        self.assertNotRegex(self.shown(starter, 100, 30), rf"(?m)  {first} *│$")

    def test_the_panel_is_readable_under_no_color(self):
        starter = self.starter()
        self.press(starter, "s", near="gone")
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            colour = cells.coloured()
        self.assertFalse(colour)
        painted = [cockpit.painted(line, 80, colour) for line in self.screen(starter, 80, 24, self.wide)]
        self.assertFalse(any("\x1b" in line for line in painted))
        text = "\n".join(painted)
        self.assertRegex(text, r"► Folder +gone")
        for told in ("cannot start: the folder gone does not exist", "[Esc] close"):
            self.assertIn(told, text)
        self.assertNotIn("[Enter]", text)

    def test_a_short_screen_drops_the_blank_lines_first(self):
        starter = self.starter()
        self.press(starter, "s")
        for sessions in ([], THREE):
            with self.subTest(sessions=len(sessions)):
                self.checked(starter)
                lines = self.screen(starter, 80, 10, sessions)
                self.assertEqual(len(lines), 10)
                panel = [line.text for line in body(lines, "NEW SESSION")]
                self.assertNotIn("", [text.strip() for text in panel])
                self.assertIn("will run:", "\n".join(panel))
                self.assertIn("[Enter] start", panel[-1])

    def test_a_short_screen_keeps_the_access_of_codex_and_the_keys(self):
        starter = self.codex()
        self.press(starter, "s")
        text = self.shown(starter, 80, 10)
        self.assertIn("asks for the rest", text)
        self.assertIn("[Enter] start", text)

    def test_a_very_short_screen_keeps_the_keys_and_names_full_access(self):
        starter = self.codex()
        self.press(starter, "s", BACK_TAB, RIGHT)
        starter.panel.typed = "orchard/" + "../orchard/" * 12
        for columns, rows in ((80, 10), (100, 9), (100, 6)):
            for sessions in ([], THREE):
                with self.subTest(columns=columns, rows=rows, sessions=len(sessions)):
                    text = self.shown(starter, columns, rows, sessions)
                    self.assertIn("full: runs all without asking", text)
                    self.assertIn("[Esc] close", text.splitlines()[-1])
                    self.assertLessEqual(len(text.splitlines()), rows)


class Bottom(Workspace):
    def test_the_bottom_holds_a_warning_and_only_the_keys_of_the_open_panel(self):
        starter = self.starter()
        self.assertIn("[s] new", self.screen(starter, 80, 24, THREE)[-1].text)
        self.press(starter, "s")
        plain, warned = self.screen(starter, 80, 24, THREE), self.screen(starter, 80, 24, THREE, "! notice")
        self.assertIn("[Enter] start", plain[-1].text)
        self.assertNotIn("[s]", plain[-1].text)
        self.assertEqual((warned[-2].text.strip(), warned[-1]), ("! notice", plain[-1]))
        self.assertNotIn("! notice", "\n".join(line.text for line in plain))


class Message(Workspace):
    def test_a_short_note_moves_no_other_line_and_goes_after_some_seconds(self):
        starter = self.starter()
        before = self.screen(starter, 80, 24, THREE)
        starter.told = "the mouse marks text now"
        starter.fade(80, 100.0)
        after = self.screen(starter, 80, 24, THREE)
        self.assertIn("the mouse marks text now", after[-1].text)
        self.assertEqual(before[:-1], after[:-1])
        starter.fade(80, 100.0 + watch.TOLD_FOR - 1)
        self.assertTrue(starter.told)
        starter.fade(80, 100.0 + watch.TOLD_FOR)
        self.assertEqual((starter.told, starter.popup), ("", ()))

    def test_the_stop_question_keeps_every_session_in_view_and_the_bottom_line_in_its_place(self):
        for columns, rows in ((140, 40), (80, 24), (80, 10), (60, 10)):
            with self.subTest(columns=columns, rows=rows):
                starter = self.starter()
                before = self.screen(starter, columns, rows, THREE)
                with mock.patch.object(watch, "installed_program", return_value="steer"):
                    starter.ask_stop(THREE[0])
                after = self.screen(starter, columns, rows, THREE)
                self.assertEqual(len(after), len(before))
                self.assertIn("[n] no, let it run", after[-1].text)
                question = body(after, "STOP A SESSION")
                self.assertIn("stop fig? y/n", "\n".join(line.text for line in question))
                above = "\n".join(line.text for line in after[: -len(question)])
                for name in ("fig", "kiwi", "lime"):
                    self.assertIn(name, above)

    def test_a_note_that_does_not_fit_one_line_opens_below_the_lanes_with_all_its_text(self):
        for told in ("no workspace is known yet. Run steer once inside your workspace,\nor make one with: steer setup FOLDER", "word " * 30):
            with self.subTest(told=told):
                starter = self.starter()
                starter.told = told
                starter.fade(80, 100.0)
                self.assertEqual(starter.told, "")
                screen = self.screen(starter, 80, 24, THREE)
                self.assertEqual(len(screen), 24)
                title, *lines = [line.text for line in body(screen, "NOTE")]
                text = "\n".join(lines).partition("└")[0]
                self.assertEqual(" ".join(text.split()), " ".join(told.split()))
                self.assertIn("[any key] close", title)

    def test_a_session_without_a_way_opens_a_note_that_says_why(self):
        session = Session(Group.IDLE, "codex", "pear", "orchard", "", None, id="thread-1", place="/work/orchard", kind=Kind.WINDOW)
        for columns, rows in ((80, 24), (76, 56), (60, 10)):
            with self.subTest(columns=columns, rows=rows):
                starter = self.starter()
                starter.take(opening.NoWay(session, opening.why_not(session)))
                screen = self.screen(starter, columns, rows, [session])
                self.assertEqual(len(screen), rows)
                note = "\n".join(line.text for line in body(screen, "CANNOT GO THERE"))
                for part in ("pear", "codex", "/work/orchard", "STEER-IT did not", "[any key] close"):
                    self.assertIn(part, note)

    def test_the_note_shows_no_folder_or_name_that_the_terminal_hides(self):
        session = Session(Group.IDLE, "codex", "secret-pear", "secret-orchard", "", None, id="thread-1", place="/work/secret-orchard", kind=Kind.WINDOW)
        starter = self.starter()
        with mock.patch.dict(os.environ, {"HERDR_ENV": "1"}), mock.patch("sys.stdout.isatty", return_value=True):
            (shown,), _ = privacy.hide([session])
        starter.take(opening.NoWay(shown, opening.why_not(shown)))
        self.assertNotIn("secret", " ".join(starter.popup))
        self.assertIn(f"Folder   {privacy.NOT_HERE}", starter.popup)

    def test_tab_opens_only_a_session_in_herdr_and_enter_opens_each(self):
        view = cockpit.View()
        view.selected = lambda: mock.Mock(session=live("pear"))
        for tabs, way, away in ((True, opening.Way("the tab garden", "", tab="w1:t2", pane="w1:p7"), True), (True, opening.Way("a window of STEER-IT", "", hosted=True), False), (True, None, False), (False, opening.Way("the tab garden", "", tab="w1:t2"), False)):
            with self.subTest(tabs=tabs, way=way):
                view.tabs, view.way_of = tabs, lambda session, way=way: way
                self.assertEqual((watch._opens(watch.DOCK_KEY, view), watch._opens("\r", view), watch._opens("x", view)), (away, True, False))

    def test_the_same_message_again_starts_its_time_again(self):
        starter = self.starter()
        starter.told = "the mouse marks text now"
        starter.fade(80, 100.0)
        starter.told = "the mouse marks text now"
        starter.fade(80, 107.9)
        starter.fade(80, 100.0 + watch.TOLD_FOR)
        self.assertTrue(starter.told)
        starter.fade(80, 107.9 + watch.TOLD_FOR)
        self.assertFalse(starter.told)
        starter.told = "the mouse marks text now"
        starter.fade(80, 107.9 + watch.TOLD_FOR)
        self.assertTrue(starter.told)

    def test_a_start_that_ends_during_the_check_breaks_nothing(self):
        starter = self.starter()
        starter.told = "running: steer start pear"

        def ends():
            starter.told = "started pear"
            return False

        starter.running = mock.Mock(is_alive=ends)
        starter.fade(80, 100.0)
        self.assertEqual(starter.told, "started pear")
        starter.running = None
        starter.fade(80, 101.0)
        starter.fade(80, 100.0 + watch.TOLD_FOR)
        self.assertEqual(starter.told, "started pear")

    def test_a_result_that_arrives_while_an_old_message_ends_stays(self):
        starter = self.starter()
        starter.told = "running: steer stop pear"
        starter.fade(80, 100.0)

        def ends():
            starter.told = "could not stop pear"
            return False

        starter.running = mock.Mock(is_alive=ends)
        starter.fade(80, 100.0 + watch.TOLD_FOR)
        self.assertEqual(starter.told, "could not stop pear")

    def test_a_note_shows_a_name_of_wide_characters_in_full(self):
        starter = self.starter()
        starter.take(opening.NoWay(live("梨" * 50), "It has ended."))
        screen = self.screen(starter, 80, 24, THREE)
        self.assertEqual("".join(line.text for line in screen).count("梨"), 50)
        self.assertLessEqual(max(cockpit.width_of(line.text) for line in screen), 80)

    def test_a_message_stays_while_a_question_is_open_or_a_start_runs(self):
        for name, value in (("stopping", live("pear")), ("running", mock.Mock(is_alive=lambda: True))):
            with self.subTest(name=name):
                starter = self.starter()
                starter.told = "running: steer start pear"
                starter.fade(80, 100.0)
                setattr(starter, name, value)
                starter.fade(80, 1000.0)
                self.assertTrue(starter.told)

    def test_a_long_message_opens_no_note_over_a_question_of_a_session(self):
        starter = self.starter()
        starter.told = "showing atlas; to come back here, press F12"
        starter.fade(20, 100.0, answers=True)
        self.assertEqual((starter.popup, starter.told), ((), "showing atlas; to come back here, press F12"))
        starter.fade(20, 101.0)
        self.assertEqual(starter.popup[:1], ("Note",))

    def test_no_escape_code_of_a_message_or_a_folder_reaches_the_terminal(self):
        starter = self.starter()
        starter.told = "first \x1b[2J line\nsecond \x1b]0;title\x07 line"
        starter.fade(80, 100.0)
        text = "".join(line.text for line in self.screen(starter, 80, 24))
        self.assertIn("second", text)
        self.assertNotRegex(text, r"[\x00-\x1f\x7f]")
        starter.take(opening.NoWay(Session(Group.IDLE, "claude", "pear\x1b[2J", "", "", None, place="/work/\x1b[2Jorchard"), "no\x1b[2J way"))
        text = "".join(line.text for line in self.screen(starter, 80, 24))
        self.assertIn("orchard", text)
        self.assertNotRegex(text, r"[\x00-\x1f\x7f]")

    def test_a_small_window_keeps_the_end_of_the_note_and_marks_the_cut(self):
        told = "open this address in your browser; nothing is allowed until you use your passkey there:\nhttp://localhost:8799/#call-1"
        for rows in (4, 5, 6):
            with self.subTest(rows=rows):
                starter = self.starter()
                starter.told = told
                starter.fade(80, 100.0)
                text = "\n".join(line.text for line in body(self.screen(starter, 80, rows), "NOTE"))
                self.assertIn("http://localhost:8799/#call-1", text)
                self.assertTrue("…" in text or all(word in text for word in told.split()), text)
                starter.take(opening.NoWay(live("pear"), "It has ended."))
                self.assertIn("It has ended.", "\n".join(line.text for line in self.screen(starter, 80, rows)))

    def test_each_paint_shows_the_open_note_until_a_key_closes_it(self):
        starter = self.starter()
        starter.take(opening.NoWay(live("pear"), "It has ended."))
        for _ in range(2):
            self.assertIn("It has ended.", "\n".join(line.text for line in self.screen(starter, 80, 24)))
        watch._box_closed(starter, starter.opener, " ")
        self.assertNotIn("It has ended.", "\n".join(line.text for line in self.screen(starter, 80, 24)))


class Stop(Workspace):
    def test_x_asks_in_one_line_and_y_runs_steer_stop(self):
        starter = self.starter()
        starter.ask_stop(live("plum"))
        screen = self.screen(starter, 80, 24, [live("plum")])
        (question,) = [line for line in screen if "y/n" in line.text]
        self.assertEqual(question.text.strip("│ "), "stop plum? y/n")
        self.assertIn("stop plum? y/n", [question.text[start:end].strip() for start, end, style in question.marks if cockpit.BOLD in style.split(";")])
        self.assertEqual(screen[-1].text.split("  "), [" [y] yes, stop it", "[n] no, let it run"])
        self.answer(starter, "y", live("plum"))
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

    def test_the_overseer_and_the_orchestrator_are_named_with_their_job(self):
        for name, asked in (
            ("Overseer", "stop the Overseer, the session that guards the workers? y/n"),
            ("Orchestrator", "stop the Orchestrator, the session that directs the projects? y/n"),
        ):
            with self.subTest(name=name):
                (self.root / "started").unlink(missing_ok=True)
                starter = self.starter()
                starter.ask_stop(live(name, "claude"))
                self.assertEqual(starter.asked(), asked)
                self.answer(starter, "y", live(name, "claude"))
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

    def test_hosted_codex_stop_rechecks_the_tab_process_and_thread(self):
        tab = engine.Window(engine.Handle("@2"), "lime", False, None, None, pane_pid=555)
        new = engine.Window(engine.Handle("@2"), "lime", False, None, None, pane_pid=777)
        first = Session(Group.IDLE, "codex", "work", "", "", None, pid=111, id="first")
        second = Session(Group.IDLE, "codex", "work", "", "", None, pid=222, id="second")
        for windows, sessions in (([], [first]), ([new], [first]), ([tab], []), ([tab], [second]), ([tab], [first, second])):
            with self.subTest(windows=windows, sessions=sessions), mock.patch.object(os, "getsid", return_value=555):
                host = mock.create_autospec(engine.TmuxEngine, instance=True)
                host.shown.return_value = None
                host.windows.return_value = [tab]
                opener = opening.Opener(host)
                opener.refresh()
                starter = watch.Starter(self.workspace, opener)
                chosen = privacy._shown(opener.link_codex([first])[0], True, False)
                self.assertFalse(chosen.id)
                starter.ask_stop(chosen)
                self.assertEqual(starter.asked(), "close Codex tab lime? y/n")
                host.windows.return_value = windows
                with mock.patch.object(codex, "read", return_value=sessions):
                    self.answer(starter, "y", chosen)
                self.assertIn("could not verify", starter.told)
                host.close.assert_not_called()
                self.assertEqual(self.started(starter), [])

    def test_a_hosted_codex_session_stops_by_its_tab_with_its_text_shown_or_hidden(self):
        tab = engine.Window(engine.Handle("@2"), "lime", False, None, None, pane_pid=555)
        for name, private in (("Pay the pear bill", True), ("first", True), ("Pay the pear bill", False)):
            with self.subTest(name=name, private=private), mock.patch.object(os, "getsid", return_value=555):
                session = Session(Group.IDLE, "codex", name, "orchard", "", None, pid=111, id="first")
                host = mock.create_autospec(engine.TmuxEngine, instance=True)
                host.shown.return_value = None
                host.windows.return_value = [tab]
                opener = opening.Opener(host)
                opener.refresh()
                starter = watch.Starter(self.workspace, opener)
                chosen = privacy._shown(opener.link_codex([session])[0], True, private)
                starter.ask_stop(chosen)
                self.assertEqual(starter.asked(), "close Codex tab lime? y/n")
                with mock.patch.object(codex, "read", return_value=[session]):
                    self.answer(starter, "y", chosen)
                self.assertEqual(starter.told, "closed Codex tab lime")
                host.close.assert_called_once_with(tab.handle)

    def test_external_codex_cannot_stop_a_tab_with_the_same_name(self):
        host = mock.create_autospec(engine.TmuxEngine, instance=True)
        starter = watch.Starter(self.workspace, opening.Opener(host))
        starter.ask_stop(Session(Group.IDLE, "codex", "lime", "", "", None))
        self.assertIn("cannot match", starter.told)
        self.assertIsNone(starter.stopping)
        host.close.assert_not_called()

    def test_codex_stops_by_its_thread_and_copilot_by_its_name(self):
        thread = "019b0d6e-5a1f-7c11-9b8e-0a6c2b9e1f31"
        for session, target in ((Session(Group.IDLE, "codex", "fix the tests", "work", "", None, id=thread), thread), (live("pear", "copilot"), "pear")):
            with self.subTest(tool=session.tool):
                (self.root / "started").unlink(missing_ok=True)
                starter = self.starter()
                starter.sessions = [session]
                starter.ask_stop(session)
                self.answer(starter, "y", session)
                self.assertEqual(self.started(starter), [f"stop {target} --tool {session.tool}|{self.workspace}"])

    def test_in_herdr_a_copilot_session_that_only_shows_the_name_of_its_tab_is_not_stopped(self):
        own = replace(live("fig", "copilot"), tab_name="fig")
        other = replace(live("plum", "copilot"), tab_name="fig", name_of_tab_only=True)
        unknown = Session(Group.WAITING, "copilot", "fig", "work", "", None, tab_name="fig", name_of_tab_only=True)
        refused = "fig cannot be stopped by name; stop it in its window"
        for case, sessions, told in (
            ("its own tab", [own], None),
            ("another session is in the tab", [other, replace(own, tab_name="")], refused),
            ("a pane without a known session", [unknown], refused),
            ("both are in the tab", [other, own], refused),
            ("both are in the tab, the own session is chosen", [own, other], "two live sessions have the name fig; stop it in its window"),
        ):
            with self.subTest(case), mock.patch.dict(os.environ, {"HERDR_ENV": "1"}):
                (self.root / "started").unlink(missing_ok=True)
                shown, _ = privacy.hide(sessions)
                starter = self.starter()
                starter.sessions = shown
                starter.ask_stop(shown[0])
                if told:
                    self.assertIsNone(starter.stopping)
                    self.assertEqual(starter.told, told)
                    continue
                self.answer(starter, "y", *shown)
                self.assertEqual(self.started(starter), [f"stop fig --tool copilot|{self.workspace}"])

    def test_y_stops_nothing_when_another_copilot_session_took_the_tab_after_the_question(self):
        own = replace(live("fig", "copilot"), tab_name="fig")
        other = replace(live("plum", "copilot"), tab_name="fig", name_of_tab_only=True)
        with mock.patch.dict(os.environ, {"HERDR_ENV": "1"}):
            (first,), _ = privacy.hide([own])
            (later,), _ = privacy.hide([other])
        starter = self.starter()
        starter.sessions = [first]
        starter.ask_stop(first)
        starter.sessions = [later]
        self.answer(starter, "y", later)
        self.assertEqual(starter.told, "fig changed since the question; nothing was stopped")
        self.assertEqual(self.started(starter), [])

    def test_a_stopped_name_is_forgotten_once_its_session_is_gone(self):
        starter = self.starter()
        starter.ask_stop(live("plum"))
        self.answer(starter, "y", live("plum"))
        self.started(starter)
        self.assertIn("plum", starter.stopped)
        starter.tidy([])
        self.assertNotIn("plum", starter.stopped)

    def test_y_stops_nothing_while_another_window_is_shown(self):
        hosting = mock.Mock()
        hosting.windows.return_value = []
        hosting.shown.return_value = "@3"
        starter = watch.Starter(self.workspace, opening.Opener(hosting), installed("claude"), allowed)
        starter.ask_stop(live("plum"))
        self.answer(starter, "y", live("plum"))
        self.assertEqual(starter.told, "the stop question for plum was not on screen yet; nothing was stopped")
        hosting.shown.return_value = None
        starter.ask_stop(live("plum"))
        self.answer(starter, "y", live("plum"))
        self.assertEqual(self.started(starter), [f"stop plum --tool claude|{self.workspace}"])

    def test_y_within_0_4_seconds_of_the_question_asks_again(self):
        starter = self.starter()
        starter.ask_stop(live("plum"))
        self.press(starter, "y", sessions=[live("plum")])
        starter.seen()
        self.press(starter, "y", sessions=[live("plum")])
        self.assertEqual(starter.asked(), "press y again to stop plum? y/n")
        self.assertEqual(self.started(starter), [])
        self.answer(starter, "y", live("plum"))
        self.assertEqual(self.started(starter), [f"stop plum --tool claude|{self.workspace}"])

    def test_the_answer_key_of_an_expired_or_cancelled_question_changes_nothing_for_2_seconds(self):
        for close, told in ((None, "the question expired; nothing changed"), ("n", "the stop question was cancelled; nothing changed")):
            with self.subTest(close=close):
                starter = self.starter()
                starter.ask_stop(live("plum"))
                starter.seen()
                closed = time.monotonic() + (31 if close is None else 1)
                with mock.patch.object(watch.time, "monotonic", return_value=closed):
                    if close is None:
                        starter.poll()
                    else:
                        self.press(starter, close, sessions=[live("plum")])
                        self.assertEqual(starter.told, told)
                        self.assertTrue(starter.take_acted())
                with mock.patch.object(watch.time, "monotonic", return_value=closed + 1.9):
                    self.assertTrue(starter.swallows("y"))
                    self.assertEqual(starter.told, told)
                    self.assertFalse(starter.swallows("q"))
                with mock.patch.object(watch.time, "monotonic", return_value=closed + 2.1):
                    self.assertFalse(starter.swallows("y"))

    def test_the_answer_keys_reach_the_open_start_panel(self):
        starter = self.starter()
        starter.ask_stop(live("plum"))
        starter.seen()
        self.press(starter, "n", "s", TAB, TAB)
        self.assertFalse(starter.swallows("y"))
        self.press(starter, "y")
        panel = starter.panel
        self.assertIsNotNone(panel)
        if panel is not None:
            self.assertEqual(panel.focus, start_panel.SESSION_NAME)
            self.assertEqual(panel.plan(starter.taken()).name, "orchardy")

    def test_the_stop_question_keeps_y_n_in_50_columns(self):
        for session, asked in (
            (Session(Group.IDLE, "copilot", "名前の長いセッションの名前ですよ名前の長いセッション", "work", "", None, id="c0a1"), "? y/n"),
            (live("Overseer"), "stop the Overseer? y/n"),
            (live("Orchestrator"), "stop the Orchestrator? y/n"),
            (live("a-very-long-session-name-for-the-plum-orchard-work"), "? y/n"),
        ):
            with self.subTest(name=session.name):
                starter = self.starter()
                starter.ask_stop(session)
                lines = [line for line in self.screen(starter, 50, 24, [session]) if "stop" in line.text and "y/n" in line.text]
                self.assertEqual(len(lines), 1)
                self.assertTrue(lines[0].text.rstrip().endswith(asked), lines[0].text)
                self.assertLessEqual(cockpit.width_of(lines[0].text), 50)

    def test_y_stops_nothing_when_the_session_changed_or_went(self):
        for now in ([Session(Group.IDLE, "claude", "plum", "work", "", None, id="id-new")], [], [ended("plum")]):
            with self.subTest(now=now):
                starter = self.starter()
                starter.ask_stop(live("plum"))
                self.answer(starter, "y", *now)
                self.assertEqual(starter.told, "plum changed since the question; nothing was stopped")
                self.assertEqual(self.started(starter), [])

    def test_the_question_expires_after_30_seconds(self):
        starter = self.starter()
        starter.ask_stop(live("plum"))
        starter.seen()
        with mock.patch.object(watch.time, "monotonic", return_value=time.monotonic() + 31):
            starter.poll()
        self.assertIsNone(starter.stopping)
        self.assertEqual(starter.told, "the stop question expired; nothing was stopped")
        self.press(starter, "y", sessions=[live("plum")])
        self.assertEqual(self.started(starter), [])

    def test_y_after_30_seconds_stops_nothing_even_before_the_next_tick(self):
        starter = self.starter()
        starter.ask_stop(live("plum"))
        starter.seen()
        with mock.patch.object(watch.time, "monotonic", return_value=time.monotonic() + 31), mock.patch.object(starter, "pressed_at", side_effect=lambda: watch.time.monotonic()):
            starter.press("y", [live("plum")], "")
        self.assertEqual(starter.told, "the stop question expired; nothing was stopped")
        self.assertEqual(self.started(starter), [])

    def test_a_session_without_an_id_is_matched_by_its_name(self):
        plain = Session(Group.IDLE, "claude", "plum", "work", "", None)
        starter = self.starter()
        starter.ask_stop(plain)
        self.answer(starter, "y", plain)
        self.assertEqual(self.started(starter), [f"stop plum --tool claude|{self.workspace}"])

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
        self.press(starter, "s", TAB, RIGHT, TAB, TAB, *"hello", ENTER)
        prompt = Path(hosting.open.call_args.args[1][-1])
        self.assertTrue(prompt.exists())
        starter.tidy([live("orchard", "claude")])
        self.assertTrue(prompt.exists())
        starter.forget()
        self.assertFalse(prompt.exists())


class Pasted(Workspace):
    def keys(self, *reads: str) -> list[str]:
        pasting = watch.Pasting()
        return [key for read in reads for key in pasting.grouped(cockpit.tokens(read))]

    def test_a_multi_line_paste_goes_into_first_message_as_one_line_and_starts_nothing(self):
        starter = self.starter()
        self.press(starter, "s", TAB, TAB, TAB, *self.keys("\x1b[200~fix the tests\r\nthen x\ny\r\x1b[201~"), sessions=[live("plum")])
        panel = starter.panel
        self.assertIsNotNone(panel)
        if panel is not None:
            self.assertEqual(panel.focus, start_panel.MESSAGE)
            self.assertEqual(panel.message, "fix the tests then x y ")
        self.assertIsNone(starter.stopping)
        self.assertEqual(self.started(starter), [])

    def test_a_paste_is_dropped_where_no_text_field_has_focus(self):
        starter = self.starter("claude", "codex")
        self.press(starter, "s", TAB, *self.keys("\x1b[200~\x1b[C\r\x1b[201~"))
        panel = starter.panel
        self.assertIsNotNone(panel)
        if panel is not None:
            self.assertEqual(panel.tools[panel.tool], "claude")
        self.press(starter, ESC, *self.keys("\x1b[200~s\r\x1b[201~"))
        self.assertIsNone(starter.panel)
        self.assertEqual(self.started(starter), [])

    def test_the_rest_of_a_read_after_a_paste_end_is_dropped(self):
        self.assertEqual(self.keys("\x1b[200~abc\x1b[201~\rq\x1b[201~"), [start_panel.PASTED + "abc"])
        starter = self.starter()
        self.press(starter, "s", TAB, TAB, TAB, *self.keys("\x1b[200~abc\x1b[201~\r\x1b[201~"))
        self.assertIsNotNone(starter.panel)
        self.assertEqual(self.started(starter), [])

    def test_a_second_paste_after_a_paste_end_stays_text(self):
        keys = self.keys("\x1b[200~a\x1b[201~\rq\x1b[200~b\nc\x1b[201~\r")
        self.assertEqual(keys, [start_panel.PASTED + "a", start_panel.PASTED + "b\nc"])

    def test_a_paste_split_over_two_reads_stays_text(self):
        keys = self.keys("\x1b[200~hello\n", "x\ny\x1b[201~", "q")
        self.assertEqual(keys, [start_panel.PASTED + "hello\n", start_panel.PASTED + "x\ny", "q"])

    def read(self, *reads: bytes, pasting: watch.Pasting | None = None, asks_to_stop: bool = False) -> list[str] | None:
        stdin = mock.Mock()
        stdin.fileno.return_value = 0
        with (
            mock.patch.object(watch.sys, "stdin", stdin),
            mock.patch.object(watch.os, "read", side_effect=list(reads)),
            mock.patch.object(watch.select, "select", return_value=([], [], [])),
        ):
            return watch._pressed(watch.mouse.Mouse(), pasting or watch.Pasting(), asks_to_stop)

    def test_alt_and_a_character_is_no_escape_for_an_open_stop_question(self):
        for sent, left in ((b"\x1b3", []), (b"\x1b0y", ["y"]), (b"\x1by", []), (b"\x1b", ["\x1b"]), (b"n", ["n"]), (b"\x1b[B", ["\x1b[B"]), (b"\x1b[51;3u", ["\x1b[51;3u"])):
            with self.subTest(sent=sent):
                self.assertEqual(self.read(sent, asks_to_stop=True), left)
        self.assertEqual(self.read(b"\x1b3"), ["\x1b", "3"])

    def test_a_stray_paste_end_is_no_end_of_input(self):
        self.assertEqual(self.read(b"\x1b[201~"), [])

    def test_the_end_of_input_ends_the_cockpit_also_inside_a_paste(self):
        pasting = watch.Pasting()
        pasting.open = True
        self.assertIsNone(self.read(b"", pasting=pasting))
        self.assertIsNone(self.read(b""))

    def test_the_key_after_a_start_in_the_same_read_is_dropped(self):
        starter = self.starter()
        self.press(starter, "s")
        starter.press(ENTER, [], "")
        self.assertTrue(starter.take_acted())
        self.assertFalse(starter.take_acted())
        self.assertEqual(self.started(starter), [f"start orchard --tool claude --role worker|{self.workspace / 'orchard'}"])


class Asking:
    def __init__(self) -> None:
        self.answers: list[str] = []

    def open(self) -> bool:
        return not self.answers

    def line(self) -> str:
        return "Show what each agent is doing?" if self.open() else ""

    def press(self, pressed: str) -> str | None:
        self.answers.append(pressed)
        return f"saved {pressed}"


class Reading(Workspace):
    def test_the_reading_question_is_not_drawn_under_another_question(self):
        starter = self.starter()
        asking = Asking()
        self.assertEqual(watch.question(asking, "", starter), "Show what each agent is doing?")
        self.assertEqual(watch.question(asking, "call", starter), "")
        starter.ask_stop(live("plum"))
        self.assertEqual(watch.question(asking, "", starter), "")
        starter.stopping = None
        self.press(starter, "s")
        self.assertEqual(watch.question(asking, "", starter), "")

    def test_the_activity_key_is_text_in_the_name_field(self):
        starter = self.starter()
        self.press(starter, "s", TAB, TAB)
        self.assertTrue(starter.press("a", [], ""))
        panel = starter.panel
        self.assertIsNotNone(panel)
        if panel is not None:
            self.assertEqual(panel.plan(starter.taken()).name, "orcharda")


class Wrapped(Workspace):
    def test_a_long_refusal_keeps_its_reason_and_its_fix_and_shortens_the_path(self):
        deep = "/" + "/".join(f"folder-number-{number}" for number in range(12)) + "/roles"
        told = f"no worker role file at {deep}; add one with steer role add worker"
        starter = self.starter(rule=lambda tool, kind, folder: start_panel.Verdict(told))
        self.press(starter, "s", CTRL_R)
        box = body(self.screen(starter, 80, 24, THREE), "NEW SESSION")
        text = " ".join(line.text.strip() for line in box)
        for kept in ("cannot start: no worker role file at", "…", "/roles;", "add one with steer role add worker"):
            self.assertIn(kept, text)
        self.assertLessEqual(len([line for line in box if "cannot start" in line.text or "steer role add" in line.text or "…" in line.text]), 4)
        self.assertLessEqual(max(cockpit.width_of(line.text) for line in box), 80)
        self.assertLess(len(box), 24)

    def test_a_refused_start_offers_no_enter(self):
        starter = self.starter(rule=lambda tool, kind, folder: start_panel.Verdict("no worker role file for claude in this repository"))
        self.press(starter, "s")
        text = self.shown(starter)
        self.assertNotIn("[Enter]", text)
        self.assertIn("[Esc] close", text)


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

    def test_a_window_that_ended_with_its_session_is_not_named_while_the_list_is_old(self):
        with subprocess.Popen(["/bin/true"]) as ended:
            ended.wait()
        for pid, named in ((ended.pid, False), (os.getpid(), True), (None, True)):
            with self.subTest(pid=pid):
                hosting = mock.Mock()
                hosting.windows.return_value = [watch.engine.Window(watch.engine.Handle("@3"), "plum", False, None, None, "claude:name:plum")]
                opener = opening.Opener(hosting)
                plum = replace(live("plum"), pid=pid)
                opener.know([plum])
                opener.refresh()
                hosting.windows.return_value = []
                opener.read_at = None
                opener.refresh()
                self.assertEqual(opener.detached([plum], time.monotonic() + 1), [plum] if named else [])

    def test_a_session_that_starts_again_under_the_name_of_an_ended_one_is_named_only_for_its_own_window(self):
        with subprocess.Popen(["/bin/true"]) as process:
            process.wait()
        old, new = replace(live("plum"), pid=process.pid), replace(live("plum"), id="id-new", pid=os.getpid())
        for listed, in_a_window in ((True, True), (True, False), (False, True)):
            with self.subTest(old_row_listed=listed, in_a_window=in_a_window):
                hosting = mock.Mock()
                opener = opening.Opener(hosting)

                def look(handle, *sessions, hosting=hosting, opener=opener):
                    hosting.windows.return_value = [watch.engine.Window(watch.engine.Handle(handle), "plum", False, None, None, "claude:name:plum")] if handle else []
                    opener.know(list(sessions))
                    opener.read_at = None
                    opener.refresh()
                    return opener.detached(list(sessions), time.monotonic() + 1)

                self.assertEqual(look("@3", old), [])
                self.assertEqual(look("", *([old] if listed else [])), [])
                self.assertEqual(look("@4" if in_a_window else "", new), [])
                self.assertEqual(look("@4", new), [])
                self.assertEqual(look("", new), [new])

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
