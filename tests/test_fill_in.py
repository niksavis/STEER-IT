import os
from dataclasses import replace
from unittest import mock

from steer_it import fill_in, idle, opening, seen
from steer_it.session import Group, Session
from tests.test_engine import wait_until
from tests.test_host_enter import Stubbed

LINE = fill_in.words(3, "[1] Go ahead")
RULE = "\u2500" * 60
FERN = Session(Group.IDLE, "claude", "fern", "/tmp", "", None, id="fern-1")


def program(*above: str, typed: str = "") -> str:
    drawn = "\\r\\n".join([*above, RULE, f"\u276f {typed}", RULE])
    return f"printf '\\033[2J\\033[H{drawn}\\033[{len(above) + 2};{3 + len(typed)}H'; exec cat"


class Types(Stubbed):
    def setUp(self):
        super().setUp()
        self._cockpit()

    def screen(self, handle):
        return self._engine("capture-pane", "-p", "-J", "-t", handle)

    def tab(self, *above, shown=""):
        handle = self._hosted("fern", shown or program(*above))
        wait_until(lambda: RULE in self.screen(handle), "the input line")
        return handle, replace(FERN, pid=next(pane.pid for pane in self.hosting.panes() if pane.window == handle))

    def test_the_line_is_one_line_and_says_when_it_is_cut(self):
        self.assertEqual(fill_in.words(2, "one\n two\tthree"), "Answer to task 2: one two three | To take it over, run: steer ask --wait")
        said = fill_in.words(2, "pear " * 200)
        self.assertLess(len(said), 520)
        self.assertIn("cut here", said)
        self.assertTrue(said.endswith("steer ask --wait"))

    def test_the_text_stands_in_the_empty_line_and_is_not_sent(self):
        handle, session = self.tab("the last answer")
        for why in ("", fill_in.HOLDS):
            self.assertEqual(fill_in.put(session, handle, LINE), why)
            self.assertEqual(self.screen(handle).count("Answer to task 3"), 1)

    def test_a_draft_and_a_question_get_no_text(self):
        asks = "\\r\\n".join((RULE, "Do you want to proceed?", "\u276f 1. Yes", "  2. No"))
        for shown, why in ((program(typed="pear"), fill_in.HOLDS), (f"printf '\\033[2J\\033[H{asks}'; exec cat", fill_in.OPEN)):
            with self.subTest(why):
                handle, session = self.tab(shown=shown)
                self.assertEqual(fill_in.put(session, handle, LINE), why)
                self.assertNotIn("Answer", self.screen(handle))

    def test_codex_and_copilot_get_no_text_in_an_empty_line(self):
        handle, session = self.tab()
        for tool in ("codex", "copilot"):
            with self.subTest(tool):
                self.assertEqual(fill_in.put(replace(session, tool=tool), handle, LINE), fill_in.BY_HAND)
                self.assertEqual(opening.Opener(self.hosting).fill(replace(session, tool=tool, tab=handle), LINE), fill_in.BY_HAND)
        self.assertNotIn("Answer", self.screen(handle))

    def test_a_tab_that_is_scrolled_back_goes_to_its_end_and_takes_the_text(self):
        handle, session = self.tab("the last answer")
        self._engine("copy-mode", "-t", handle)
        self.assertEqual(fill_in.put(session, handle, LINE), "")
        self.assertEqual(self.screen(handle).count("Answer to task 3"), 1)

    def test_a_tab_that_is_gone_or_of_another_session_gives_a_reason(self):
        _, session = self.tab()
        other, _ = self.tab()
        for handle in (fill_in.engine.Handle("@999"), other):
            self.assertEqual(fill_in.put(session, handle, LINE), fill_in.NO_ANSWER)
        self.assertNotIn("Answer", self.screen(other))


class Decides(Stubbed):
    def fills(self, session):
        with mock.patch.object(fill_in, "put", return_value="") as put:
            return opening.Opener(self.hosting).fill(session, LINE), put.call_count

    def test_a_session_that_hears_by_itself_gets_no_text_in_its_line(self):
        self._cockpit()
        resting = replace(FERN, tab=self._hosted("fern", "exec sleep 600"), pid=os.getpid())
        for group in (Group.WORKING, Group.WAITING):
            self.assertEqual(self.fills(replace(resting, group=group)), (fill_in.IN_ITS_TURN, 0))
        self.assertEqual(self.fills(replace(resting, group=Group.STOPPED)), (fill_in.STOPPED, 0))
        self.assertEqual(self.fills(resting), ("", 1))
        with idle._only((os.getpid(), seen.started(os.getpid()), ""), idle.BRING):
            self.assertEqual(self.fills(resting), (None, 0))
        self.assertEqual(self.fills(resting), ("", 1))

    def test_a_session_without_a_tab_of_steer_it_gives_the_reason(self):
        self._cockpit()
        self.assertEqual(self.fills(FERN), (fill_in.NO_ANSWER, 0))
        self.assertEqual(opening.Opener().fill(FERN, LINE), fill_in.NO_ANSWER)
