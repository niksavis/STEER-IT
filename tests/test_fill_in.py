import os
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import fill_in, idle, opening, seen
from steer_it.session import Group, Session
from tests.test_engine import wait_until
from tests.test_host_enter import Stubbed

SCREENS = Path(__file__).parent / "fixtures/herdr"
LINE = fill_in.words(3, "[1] Go ahead")
RULE = "\u2500" * 60
FERN = Session(Group.IDLE, "codex", "fern", "/tmp", "", None, id="fern-1")


def codex(*above: str, sign: str = "\u203a", typed: str = "") -> str:
    rows = [*above, RULE, f"{sign} {typed}", RULE]
    drawn = "\\r\\n".join(rows)
    return f"printf '\\033[2J\\033[H{drawn}\\033[{len(above) + 2};{3 + len(typed)}H'; exec cat"


class Judges(Stubbed):
    def judged(self, name, *above, across=2):
        text = "\n".join([*above, (SCREENS / f"{name}.ansi").read_text(encoding="utf-8")])
        tool = name.partition("-")[0]
        plain = [fill_in.delivery.COLOR.sub("", line) for line in text.split("\n")]
        down = max(number for number, line in enumerate(plain) if line.startswith(fill_in.SIGNS[tool]) or fill_in.SIGNS[tool] in line)
        return fill_in.missing(text, across, down, tool)

    def test_only_an_empty_input_line_at_rest_takes_the_text(self):
        for name, why in (("codex-empty", ""), ("copilot-empty", ""), ("codex-half-typed", fill_in.HOLDS), ("copilot-half-typed", fill_in.HOLDS), ("codex-approval", fill_in.OPEN), ("copilot-permission", fill_in.OPEN), ("copilot-trust", fill_in.OPEN)):
            with self.subTest(name):
                self.assertEqual(self.judged(name), why)

    def test_a_menu_or_work_above_an_empty_input_line_takes_no_text(self):
        for above, why in (("\u2022 Working (3s \u2022 esc to interrupt)", fill_in.WORKS), ("\u203a 2. Tell me more", fill_in.OPEN), ("  2. A step of the answer", ""), ("  enter to select", fill_in.OPEN)):
            with self.subTest(above):
                self.assertEqual(self.judged("codex-empty", above, ""), why)

    def test_a_draft_of_several_rows_is_text_that_was_not_sent(self):
        self.assertEqual(fill_in.missing("\n".join((RULE, "\u203a a long draft", "  goes on", "  and on", RULE, "")), 8, 3, "codex"), fill_in.HOLDS)

    def test_a_cursor_away_from_the_begin_of_the_line_takes_no_text(self):
        self.assertEqual(self.judged("codex-empty", across=5), fill_in.HOLDS)

    def test_the_line_is_one_line_and_says_when_it_is_cut(self):
        self.assertEqual(fill_in.words(2, "one\n two\tthree"), "Answer to task 2: one two three | To take it over, run: steer ask --wait")
        said = fill_in.words(2, "pear " * 200)
        self.assertLess(len(said), 520)
        self.assertIn("cut here", said)
        self.assertTrue(said.endswith("steer ask --wait"))


class Types(Stubbed):
    def setUp(self):
        super().setUp()
        self._cockpit()

    def screen(self, handle):
        return self._engine("capture-pane", "-p", "-J", "-t", handle)

    def tab(self, program):
        handle = self._hosted("fern", program)
        wait_until(lambda: RULE in self.screen(handle), "the input line")
        return handle

    def test_the_text_stands_in_the_empty_line_and_is_not_sent(self):
        handle = self.tab(codex("the last answer"))
        self.assertEqual(fill_in.put(FERN, handle, LINE), "")
        self.assertEqual(self.screen(handle).count("Answer to task 3"), 1)
        self.assertEqual(fill_in.put(FERN, handle, LINE), fill_in.HOLDS)
        self.assertEqual(self.screen(handle).count("Answer to task 3"), 1)

    def test_a_draft_a_question_work_and_another_program_get_no_text(self):
        for program, why in ((codex(typed="pear"), fill_in.HOLDS), (codex("\u203a 1. Yes", "  2. No"), fill_in.OPEN), (codex("\u2022 Working (3s \u2022 esc to interrupt)"), fill_in.WORKS), (codex(sign="$"), fill_in.OPEN)):
            with self.subTest(why):
                handle = self.tab(program)
                self.assertEqual(fill_in.put(FERN, handle, LINE), why)
                self.assertNotIn("Answer", self.screen(handle))

    def test_an_empty_line_of_claude_code_takes_the_text_and_a_draft_does_not(self):
        for typed, why in (("", ""), ("pear", fill_in.HOLDS)):
            with self.subTest(typed):
                handle = self.tab(codex(sign="\u276f", typed=typed))
                pid = next(pane.pid for pane in self.hosting.panes() if pane.window == handle)
                self.assertEqual(fill_in.put(replace(FERN, tool="claude", pid=pid), handle, LINE), why)
                self.assertEqual("Answer to task 3" in self.screen(handle), not why)

    def test_a_tab_that_is_scrolled_back_goes_to_its_end_and_takes_the_text(self):
        handle = self.tab(codex("the last answer"))
        self._engine("copy-mode", "-t", handle)
        self.assertEqual(fill_in.put(FERN, handle, LINE), "")
        self.assertEqual(self.screen(handle).count("Answer to task 3"), 1)

    def test_a_tab_that_is_gone_gives_a_reason(self):
        self.assertEqual(fill_in.put(FERN, fill_in.engine.Handle("@999"), LINE), fill_in.NO_ANSWER)


class Decides(Stubbed):
    def fills(self, session):
        with mock.patch.object(fill_in, "put", return_value="") as put:
            return opening.Opener(self.hosting).fill(session, LINE), put.call_count

    def test_a_session_that_hears_by_itself_gets_no_text_in_its_line(self):
        self._cockpit()
        handle = self._hosted("fern", "exec sleep 600")
        here = replace(FERN, tab=handle, pid=os.getpid())
        self.assertEqual(self.fills(replace(here, pid=self.process(handle))), ("", 1))
        for group in (Group.WORKING, Group.WAITING):
            self.assertEqual(self.fills(replace(here, tool="claude", group=group)), (fill_in.IN_ITS_TURN, 0))
        self.assertEqual(self.fills(replace(here, group=Group.STOPPED)), (fill_in.STOPPED, 0))
        resting = replace(here, tool="claude")
        self.assertEqual(self.fills(resting), ("", 1))
        with idle._only((os.getpid(), seen.started(os.getpid()), ""), idle.BRING):
            self.assertEqual(self.fills(resting), (None, 0))
        self.assertEqual(self.fills(resting), ("", 1))

    def process(self, handle):
        return next(pane.pid for pane in self.hosting.panes() if pane.window == handle)

    def test_the_text_goes_only_into_the_tab_where_the_process_of_the_session_runs(self):
        self._cockpit()
        for tool in ("codex", "copilot"):
            handles = [self.hosting.open("fern", ["sleep", "600"], {}, key=key) for key in (opening.started_key(tool, "fern"), f"{tool}:other-1")]
            for tab in ("", handles[0]):
                with self.subTest(tool, tab=tab):
                    here = replace(FERN, tool=tool, tab=tab)
                    self.assertEqual(self.fills(replace(here, pid=os.getpid())), (fill_in.NO_ANSWER, 0))
                    self.assertEqual(self.fills(here), (fill_in.NO_ANSWER, 0))
                    with mock.patch.object(fill_in, "put", return_value="") as put:
                        opening.Opener(self.hosting).fill(replace(here, pid=self.process(handles[1])), LINE)
                    self.assertEqual(put.call_args.args[1], handles[1])

    def test_a_session_without_a_tab_of_steer_it_gives_the_reason(self):
        self._cockpit()
        self.assertEqual(self.fills(FERN), (fill_in.NO_ANSWER, 0))
        self.assertEqual(opening.Opener().fill(FERN, LINE), fill_in.NO_ANSWER)
