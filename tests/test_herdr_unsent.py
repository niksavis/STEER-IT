import os
from pathlib import Path
from unittest import mock

from steer_it import delivery, herdr, host_tab, own_tab, restart
from steer_it.session import SourceError
from tests.test_move import IDENTITY
from tests import test_restart
from tests.test_restart import Restarting

SCREENS = Path(__file__).parent / "fixtures" / "herdr"
RULE = "─" * 40
READ = delivery.shown
TEXT = "its input line in its Herdr tab holds text. Send or clear the text"
DRAFT = "its Herdr tab shows a stashed draft above the input line. Bring the draft back with Ctrl+S"


def real(name):
    with (SCREENS / f"{name}.ansi").open(newline="", encoding="utf-8") as file:
        return file.read()


def frame(line, rule=RULE, above="Ready."):
    return f"{above}\r\n{rule}\r\n{line}\r\n{RULE}\r\n  manual mode on"


class InHerdr(Restarting):
    background = test_restart.ByAgents.background

    def setUp(self):
        super().setUp()
        self.panes, self.herdr_says = {}, "working"
        self.agents = self.patched(herdr, "agents", side_effect=lambda *_: [{"agent": "claude", "pane_id": pane, "agent_status": self.herdr_says, "agent_session": {"value": about[0]}} for pane, about in self.panes.items()])
        self.patched(herdr, "screen", side_effect=lambda pane, form, *_: self.panes[pane][1])
        self.patched(herdr, "processes", side_effect=lambda pane: {"shell_pid": 1, "foreground_processes": [{"pid": pid} for pid in self.panes[pane][2]]})
        self.words = {}
        read = host_tab._words
        self.patched(host_tab, "_words", side_effect=lambda pid: self.words.get(pid) or read(pid))

    def shows(self, screen, session=IDENTITY, pane="w1:p1", runs=None):
        pid = 4_000_000 + len(self.words)
        self.words[pid] = runs or ["claude"]
        self.panes[pane] = (session, screen, [pid])
        return pid

    def an_agent(self):
        with mock.patch.object(restart, "_caller"), mock.patch.object(restart.entries, "used_by", return_value=True), mock.patch.object(restart.resolver, "workspace", return_value=self.root):
            return self.run_it(person=False)

    def ends_nothing(self, window, words):
        for hard in (False, True):
            code, _, err = self.run_it("y", hard=hard)
            self.assertEqual((code, self.asked, self.calls(), window.poll()), (1, [], [], None), err)
            self.assertIn(f"plum did not restart: {words}", err)
        code, _, err = self.an_agent()
        self.assertEqual((code, self.calls(), window.poll()), (1, [], None), err)
        self.assertIn(words, err)

    def is_as_before(self, window):
        for shown in (("", "w1:p1"), ("", "")):
            self.screen.return_value = shown
            code, out, err = self.run_it("n")
            self.assertEqual((code, err, len(self.asked), self.calls(), window.poll()), (0, "", 1, [], None))
            self.assertEqual(restart.UNSENT in out, not shown[1])

    def test_a_stashed_draft_ends_nothing(self):
        window = self.session()
        for name in ("claude-stashed-named", "claude-stashed", "claude-stashed-48", "claude-stashed-44", "claude-stashed-22"):
            self.shows(real(name))
            for shown in (("", "w1:p1"), ("", "")):
                self.screen.return_value = shown
                with self.subTest(name, shown=shown):
                    self.ends_nothing(window, DRAFT)

    def test_a_stashed_draft_without_a_hint_in_a_narrow_tab_ends_nothing(self):
        window = self.session()
        self.screen.return_value = ("", "")
        for words in ("draft stashed", "2 drafts stashed", "Note   draft stashed"):
            self.shows(f"Ready.\r\n  {words}\r\n{'─' * (len(words) + 4)}\r\n❯\xa0\r\n{'─' * (len(words) + 4)}")
            with self.subTest(words):
                self.ends_nothing(window, DRAFT)

    def test_the_process_of_the_session_is_enough_when_herdr_reports_no_id_or_another_one(self):
        window = self.session()
        self.screen.return_value = ("", "")
        for session in ("", "other"):
            for screen, words in ((real("claude-half-typed-unnamed"), TEXT), (real("claude-stashed"), DRAFT)):
                self.panes["w1:p1"] = (session, screen, [window.pid])
                with self.subTest(session, words=words):
                    self.ends_nothing(window, words)
        self.panes["w1:p1"] = ("", real("claude-stashed"), [window.pid + 1])
        self.is_as_before(window)

    def test_a_full_line_below_the_frame_hides_no_text_and_no_draft(self):
        window = self.session()
        self.screen.return_value = ("", "")
        for below in (f"\r\n  status\r\n{RULE}", f"\r\n{RULE}\r\n  status\r\n{RULE}\r\n  more"):
            for screen, words in ((real("claude-half-typed-unnamed"), TEXT), (real("claude-stashed-named"), DRAFT)):
                self.shows(screen.rstrip("\r\n") + below)
                with self.subTest(below, words=words):
                    self.ends_nothing(window, words)
            self.shows(real("claude-empty-named").rstrip("\r\n") + below)
            code, out, err = self.run_it("n")
            self.assertEqual((code, err, len(self.asked), window.poll()), (0, "", 1, None))
            self.assertIn(restart.UNSENT, out)

    def test_a_draft_in_the_tab_that_herdr_names_counts_beside_a_tab_with_an_empty_line(self):
        window = self.background()
        self.patched(own_tab, "of", return_value=own_tab.Tab("w1:p1", os.getpid(), "1"))
        self.shows(real("claude-empty-named"), session="", runs=["claude", "attach", IDENTITY[:8]])
        for runs in (["claude", "agents"], ["claude"]):
            self.shows(real("claude-stashed-named"), pane="w1:p2", runs=runs)
            with self.subTest(runs):
                self.ends_nothing(window, DRAFT)

    def test_a_second_tab_that_shows_the_session_counts_beside_a_tab_with_an_empty_line(self):
        window = self.background()
        self.patched(own_tab, "of", return_value=own_tab.Tab("w1:p1", os.getpid(), "1"))
        self.shows(real("claude-empty-named"), session="", runs=["claude", "attach", IDENTITY[:8]])
        named = f"{RULE} plum ─"
        for runs, rule in ((["claude", "attach", "plum"], named), (["claude", "attach", "plu"], RULE), (["claude", "agents"], named), (["claude"], named)):
            for screen, words in ((frame("❯\xa0fig", rule), TEXT), (frame("❯\xa0", rule, f"Ready.\r\n{' ' * 20}draft stashed"), DRAFT)):
                self.shows(screen, session="", pane="w1:p2", runs=runs)
                with self.subTest(runs, words=words):
                    self.ends_nothing(window, words)
            self.shows(frame("❯\xa0", rule), session="", pane="w1:p2", runs=runs)
            with self.subTest(runs):
                self.assertEqual((self.run_it("n")[0], len(self.asked), window.poll()), (0, 1, None))

    def test_the_tab_that_herdr_names_is_read_when_herdr_lists_no_programs_there(self):
        window = self.background()
        self.screen.return_value = ("", "")
        self.shows(real("claude-stashed-named"))
        self.patched(herdr, "processes", side_effect=SourceError("no answer"))
        self.ends_nothing(window, DRAFT)

    def test_herdr_inside_a_tab_of_steer_it_hides_no_text_and_no_draft(self):
        window = self.session()
        self.patched(restart, "_host", return_value=mock.Mock(unclear="", in_shell=False, stays=False))
        there = self.patched(restart, "_screen_there", return_value=(None, host_tab.INSIDE.format(other="herdr")))
        for screen, words in ((real("claude-half-typed-unnamed"), TEXT), (real("claude-stashed-named"), DRAFT)):
            self.shows(screen)
            with self.subTest(words):
                self.assertEqual((self.run_it("n")[0], self.asked), (1, []))
                self.ends_nothing(window, words)
        self.shows(real("claude-empty-named"))
        code, out, _ = self.run_it("n")
        self.assertEqual((code, len(self.asked), window.poll()), (0, 1, None))
        self.assertIn(there.return_value[1], out)

    def test_text_in_a_frame_without_the_name_ends_nothing(self):
        window = self.session()
        self.screen.return_value = ("", "")
        for screen in (real("claude-half-typed-unnamed"), real("claude-command-unnamed"), real("claude-half-typed"), frame("❯\xa0fig", f"{RULE} pear ─"), frame("❯\xa0fig", f"{RULE} plum ─"), frame("❯\xa0fig", f"─── History 3/9 {RULE}"), frame("❯\xa0fig\r\n  and more"), frame("\x1b[38;5;248m❯ fig\x1b[39m")):
            self.shows(screen)
            with self.subTest(screen):
                self.ends_nothing(window, TEXT)

    def test_an_empty_line_gives_the_same_result_as_before(self):
        window = self.session()
        for screen in (real("claude-empty"), real("claude-empty-named"), real("claude-question"), real("claude-permission"), frame("❯\xa0", above="The words draft stashed stand in an answer."), frame("❯\xa0", above="  draft stashed"), "ready> "):
            self.shows(screen)
            with self.subTest(screen):
                self.is_as_before(window)

    def test_text_of_another_session_does_not_count(self):
        window = self.session()
        self.shows(real("claude-empty-named"))
        self.shows(real("claude-half-typed"), session="other", pane="w1:p2")
        self.is_as_before(window)

    def test_a_herdr_that_does_not_answer_gives_the_same_result_as_before(self):
        window = self.session()
        self.agents.side_effect = restart.SourceError("no answer")
        self.is_as_before(window)

    def test_text_that_comes_while_the_question_is_open_ends_nothing(self):
        window = self.session()
        self.shows(real("claude-empty-named"))

        def typed(_):
            self.shows(real("claude-stashed-named"))
            return "y"

        with mock.patch("sys.stdin.isatty", return_value=True), mock.patch("builtins.input", typed), mock.patch("sys.stdout"), mock.patch("sys.stderr") as said:
            self.assertEqual(restart.run("plum"), 1)
        self.assertIn(DRAFT, "".join(str(call.args[0]) for call in said.write.call_args_list))
        self.assertEqual((self.calls(), window.poll()), ([], None))

    def test_a_background_session_in_a_herdr_tab(self):
        window = self.background()
        for runs in (["claude", "attach", IDENTITY[:8]], ["claude", "attach", "plu"], ["claude", "agents"], ["claude"]):
            for screen, words in ((real("claude-half-typed-unnamed"), TEXT), (real("claude-stashed"), DRAFT)):
                self.shows(screen, session="", runs=runs)
                with self.subTest(runs, words=words):
                    self.ends_nothing(window, words)
            self.shows(real("claude-agents-empty"), session="", runs=runs)
            with self.subTest(runs):
                self.assertEqual((self.run_it("n")[0], len(self.asked)), (0, 1))

    def test_a_tab_that_surely_shows_an_empty_line_is_enough_for_a_background_session(self):
        window = self.background()
        shell = own_tab.Tab("w1:p1", os.getpid(), "1")
        self.patched(own_tab, "of", return_value=shell)
        self.shows(real("claude-empty-named"), session="", runs=["claude", "attach", IDENTITY[:8]])
        self.shows(real("claude-half-typed-unnamed"), session="", pane="w1:p2", runs=["claude", "agents"])
        self.assertEqual((self.run_it("n")[0], len(self.asked), window.poll()), (0, 1, None))
        self.screen.return_value = ("", "")
        self.ends_nothing(window, TEXT)

    def reads_the_tab_that_herdr_names(self):
        self.patched(herdr, "commands", side_effect=lambda pane: [self.words[pid] for pid in self.panes[pane][2]])
        self.herdr_says = "idle"
        self.screen.side_effect = READ

    def test_an_empty_line_in_another_tab_than_the_one_that_shows_the_session_is_no_proof(self):
        window = self.background()
        self.reads_the_tab_that_herdr_names()
        by_id, agents = ["claude", "attach", IDENTITY[:8]], ["claude", "agents"]
        inside = self.patched(own_tab, "of", return_value=None)
        for tab in (own_tab.Tab("w1:p1", os.getpid(), "1"), None):
            inside.return_value = tab
            for first in (frame("❯\xa0", f"{RULE} pear ─"), frame("❯\xa0"), frame("❯\xa0", f"{RULE} plum ─"), "a question"):
                for screen, words in ((frame("❯\xa0fig"), TEXT), (frame("❯\xa0", above=f"Ready.\r\n{' ' * 20}draft stashed"), DRAFT)):
                    self.shows(first, session="", runs=by_id)
                    self.shows(frame("❯\xa0"), pane="w1:p2", runs=agents)
                    self.shows(screen, session="", pane="w1:p3", runs=agents)
                    with self.subTest(first, inside=bool(tab), words=words):
                        self.assertTrue(READ("plum", IDENTITY)[1])
                        self.ends_nothing(window, words)

    def test_an_empty_line_in_another_tab_does_not_hide_that_the_tab_of_the_session_is_not_proven(self):
        window = self.background()
        self.reads_the_tab_that_herdr_names()
        by_id, agents = ["claude", "attach", IDENTITY[:8]], ["claude", "agents"]
        inside = self.patched(own_tab, "of", return_value=None)
        for tab in (own_tab.Tab("w1:p1", os.getpid(), "1"), None):
            inside.return_value = tab
            for first in ("words of an editor", frame("❯\xa0", f"{RULE} pear ─"), None):
                self.panes.clear()
                if first:
                    self.shows(first, session="", runs=by_id)
                self.shows(frame("❯\xa0"), pane="w1:p2", runs=agents)
                with self.subTest(first, inside=bool(tab)):
                    self.assertTrue(READ("plum", IDENTITY)[1])
                    code, out, err = self.run_it("n")
                    self.assertEqual((code, err, len(self.asked), self.calls(), window.poll()), (0, "", 1, [], None))
                    self.assertIn(restart.UNSENT, out)
                    with mock.patch.object(restart.ready, "given", return_value=True):
                        code, _, err = self.an_agent()
                    self.assertEqual((code, self.calls(), window.poll()), (1, [], None), err)
                    self.assertIn(f"its input line holds {restart.UNSENT}, or STEER-IT cannot read that line", err)

    def test_an_empty_line_in_the_tab_that_shows_the_session_is_enough(self):
        window = self.background()
        self.reads_the_tab_that_herdr_names()
        by_id, agents = ["claude", "attach", IDENTITY[:8]], ["claude", "agents"]
        inside = self.patched(own_tab, "of", return_value=None)
        for tab in (own_tab.Tab("w1:p1", os.getpid(), "1"), None):
            inside.return_value = tab
            for session, runs, rule in ((IDENTITY, by_id, RULE), (IDENTITY, by_id, f"{RULE} plum ─"), ("", by_id, f"{RULE} plum ─"), (IDENTITY, agents, f"{RULE} plum ─")):
                self.shows(frame("❯\xa0", rule), session=session, runs=runs)
                self.shows(frame("❯\xa0fig"), session="", pane="w1:p2", runs=agents)
                with self.subTest(session, inside=bool(tab), runs=runs, rule=rule):
                    self.assertTrue(READ("plum", IDENTITY)[1])
                    code, out, err = self.run_it("n")
                    self.assertEqual((code, err, len(self.asked), window.poll()), (0, "", 1, None))
                    self.assertNotIn(restart.UNSENT, out)

    def test_an_empty_line_in_a_herdr_tab_is_enough_for_a_restart_from_outside_herdr(self):
        window = self.background()
        by_id = ["claude", "attach", IDENTITY[:8]]
        empty, named = frame("❯\xa0"), real("claude-empty-named").replace(" pear ", " plum ")
        self.shows(real("claude-half-typed-unnamed"), session="", pane="w1:p2", runs=["claude", "agents"])
        for runs, screen in ((by_id, named), (by_id, empty), (["claude"], named)):
            for session in ("", IDENTITY):
                self.shows(screen, session=session, runs=runs)
                self.screen.return_value = ("", "w1:p1")
                with self.subTest(runs, session=session):
                    self.assertEqual((self.run_it("n")[0], len(self.asked), window.poll()), (0, 1, None))
                self.screen.return_value = ("", "")
                with self.subTest(runs, session=session, proven=False):
                    self.ends_nothing(window, TEXT)
        self.screen.return_value = ("", "w1:p1")
        for runs, screen in ((["claude", "agents"], empty), (by_id, real("claude-empty-named")), (by_id, "a question")):
            self.shows(screen, session="", runs=runs)
            with self.subTest(runs, screen=screen):
                self.ends_nothing(window, TEXT)

    def test_another_session_that_runs_itself_in_its_tab_does_not_count(self):
        window = self.background()
        self.screen.return_value = ("", "")
        pid = self.shows(real("claude-half-typed-unnamed"), session="other")
        listed = restart.claude._entries
        self.patched(restart.claude, "_entries", side_effect=lambda *given: [*listed(*given), {"pid": pid, "sessionId": "other", "name": "pear", "kind": "interactive", "status": "idle", "cwd": str(self.root)}])
        self.assertEqual((self.run_it("n")[0], len(self.asked), window.poll()), (0, 1, None))
        self.panes["w1:p1"] = ("other", frame("❯\xa0fig", f"{RULE} plum ─"), [pid])
        self.ends_nothing(window, TEXT)
