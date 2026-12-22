import contextlib
import os
import tempfile
import unittest
from dataclasses import replace
from unittest import mock

from steer_it import consent, move, move_offer, move_tab
from steer_it.move_offer import GO, OPEN, Links, MoveOffer, Step
from steer_it.session import Group, Kind, Session, SourceError

OLD, NEW = "11111111-2222-4333-8444-555555555555", "66666666-2222-4333-8444-555555555555"
SESSION = Session(Group.IDLE, "claude", "plum", "work", "", None, id=OLD, kind=Kind.WINDOW)
IDLE = move.Offer(OLD, "plum", "/work", 7, "1", (), advice=move.BY_BACKGROUND)
WORKS = move.Offer(OLD, "plum", "/work", advice=move.BY_BACKGROUND, why_not="it works", waits=True)
TAB = move_tab.OldTab("w1:t1", "w1:p1", 9, "1")
LEFT, RIGHT = "\x1b[D", "\x1b[C"


class Offers(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        clean = {name: "" for name in move.tracker.AGENTS}
        patch = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": folder.name, "XDG_STATE_HOME": folder.name, **clean})
        patch.start()
        self.addCleanup(patch.stop)
        for name in clean:
            os.environ.pop(name)
        self.now, self.work = 100.0, []
        self.look = self.patched(move, "look", return_value=IDLE)
        self.here = self.patched(move, "here", return_value=move.Moved(OLD, "plum", "abcd1234", True))
        self.find = self.patched(move_tab, "find", return_value=TAB)
        self.stays = self.patched(move_tab, "why_stays", return_value="")
        self.close = self.patched(move_tab, "close", return_value=move_tab.GONE)

    def patched(self, place, name, **about):
        patch = mock.patch.object(place, name, **about)
        self.addCleanup(patch.stop)
        return patch.start()

    def offer(self, can_go=True):
        return MoveOffer(SESSION, can_go, run=self.work.append, clock=lambda: self.now)

    def turn(self, offer, sessions=(), links=None):
        while self.work:
            self.work.pop(0)()
        offer.poll(list(sessions), links or {})

    def shown(self, offer):
        self.turn(offer)
        offer.seen()
        self.now += 1
        return offer

    def text(self, offer):
        return " ".join([offer.title(), *offer.lines(), *(f"[{key}] {told}" for key, told in offer.keys())])

    def test_a_yes_moves_the_session_in_the_mode_that_the_person_reads(self):
        for keys, mode in (((), "manual"), ((RIGHT,), "auto"), ((LEFT,), "auto"), ((RIGHT, RIGHT), "manual")):
            with self.subTest(keys):
                self.here.reset_mock()
                offer = self.shown(self.offer())
                for key in keys:
                    offer.press(key)
                    self.shown(offer)
                self.assertIn(f"‹ {mode} ›", self.text(offer))
                offer.press("y")
                self.assertIn("moves the session", self.text(offer))
                self.turn(offer)
                self.here.assert_called_once_with(IDLE, mode)
                self.assertIn(f"plum is here now It goes on in {mode} mode", self.text(offer))
                self.assertEqual(self.shown(offer).press("\r"), OPEN)
                self.assertEqual((offer.opens, offer.closed), (OLD, True))

    def test_no_key_moves_before_the_person_could_read_the_text(self):
        offer = self.offer()
        offer.press("y")
        self.turn(offer)
        offer.press("y")
        offer.seen()
        offer.press("y")
        self.now += move_offer.REST - 0.01
        offer.press("y")
        self.turn(offer)
        self.here.assert_not_called()
        self.now += 0.02
        offer.press(RIGHT)
        offer.press("y")
        self.turn(offer)
        self.here.assert_not_called()

    def test_enter_and_other_keys_do_nothing_in_the_offer(self):
        offer = self.shown(self.offer())
        for key in ("\r", "\n", " ", "\t", "x", "q", "Y", "yy", ""):
            self.assertEqual(offer.press(key), "")
        self.turn(offer)
        self.assertEqual((offer.step, offer.closed), (Step.OFFER, False))
        self.here.assert_not_called()

    def test_escape_changes_nothing_and_an_old_offer_expires(self):
        offer = self.shown(self.offer())
        offer.press("\x1b")
        self.assertTrue(offer.closed)
        offer = self.shown(self.offer())
        self.now += move_offer.STANDS_FOR
        self.turn(offer)
        self.assertEqual((offer.closed, offer.told), (True, "the offer for plum expired; nothing changed"))
        self.here.assert_not_called()
        self.assertEqual(move.setting(), move.ASK)

    def test_escape_does_not_hide_a_move_that_runs(self):
        offer = self.shown(self.offer())
        offer.press("y")
        offer.press("\x1b")
        self.assertFalse(offer.closed)
        self.assertEqual(offer.keys(), [])

    def test_the_window_is_offered_only_when_there_is_a_way(self):
        offer = self.shown(self.offer())
        self.assertEqual((offer.press("w"), offer.closed), (GO, True))
        self.look.return_value = WORKS
        offer = self.shown(self.offer(can_go=False))
        self.assertEqual((offer.press("w"), offer.closed), ("", False))
        self.assertNotIn("[w]", self.text(offer))
        self.assertIn("go to its window yourself", self.text(offer))

    def test_the_offer_names_what_gets_lost_and_puts_the_other_way_first_when_something_ends(self):
        offer = self.shown(self.offer())
        for part in ("text that you did not send", "commands in the background", "a timer", "a model or effort"):
            self.assertIn(part, self.text(offer))
        self.assertGreater(self.text(offer).index("/background"), self.text(offer).index("STEER-IT ends it"))
        self.look.return_value = replace(IDLE, lost=("1 running command",))
        text = self.text(self.shown(self.offer()))
        self.assertIn("This ends: 1 running command", text)
        self.assertLess(text.index("/background"), text.index("STEER-IT ends it"))

    def test_the_advice_follows_the_agent_of_the_session(self):
        for base in (IDLE, WORKS):
            for advice, there, missing in ((move.BY_BACKGROUND, "type /background", "Do not type"), (move.ROLE_ENDS, "Do not type /background", "To lose nothing"), ("", "", "/background")):
                with self.subTest(waits=base.waits, advice=advice):
                    self.look.return_value = replace(base, advice=advice)
                    text = self.text(self.shown(self.offer()))
                    self.assertIn(there, text)
                    self.assertNotIn(missing, text)

    def test_a_session_that_works_has_no_yes_until_it_is_idle(self):
        self.look.return_value = WORKS
        offer = self.shown(self.offer())
        for key in ("y", "a", RIGHT):
            offer.press(key)
        self.turn(offer)
        self.assertEqual(offer.step, Step.OFFER)
        self.assertNotIn("[y]", self.text(offer))
        self.look.side_effect = SourceError("no list now")
        self.now += move_offer.AGAIN_AFTER
        self.turn(offer)
        self.turn(offer)
        self.assertEqual(offer.step, Step.OFFER)
        self.look.side_effect, self.look.return_value = None, IDLE
        self.now += move_offer.AGAIN_AFTER
        self.turn(offer)
        offer.press("y")
        self.turn(offer)
        self.here.assert_not_called()
        self.assertIn("[y] move it here", self.text(offer))
        self.shown(offer).press("y")
        self.turn(offer)
        self.here.assert_called_once()

    def test_a_session_that_came_by_background_is_opened_under_its_new_id(self):
        self.look.return_value = WORKS
        offer = self.shown(self.offer())
        new = replace(SESSION, id=NEW, kind=Kind.BACKGROUND, attach_id="66666666")
        self.turn(offer, [new], {"other": OLD})
        self.assertEqual(offer.step, Step.OFFER)
        self.turn(offer, [new], {NEW: OLD})
        self.assertIn("plum is here now It came by /background and kept its mode", self.text(offer))
        self.assertEqual((self.shown(offer).press("\r"), offer.opens), (OPEN, NEW))

    def test_a_refusal_and_a_failed_move_are_shown(self):
        self.look.return_value = move.Offer(OLD, "plum", why_not="it runs in a sandbox")
        offer = self.shown(self.offer())
        self.assertIn("It cannot move here: it runs in a sandbox.", self.text(offer))
        self.look.return_value = IDLE
        self.here.side_effect = SourceError("plum ended. Go on by hand: claude --resume")
        offer = self.shown(self.offer())
        offer.press("y")
        self.turn(offer)
        self.assertIn("plum did not move plum ended. Go on by hand: claude --resume", self.text(offer))
        self.look.side_effect = OSError("no program")
        self.assertIn("no program", self.text(self.shown(self.offer())))

    def test_always_is_saved_only_after_the_person_read_it(self):
        offer = self.shown(self.offer())
        offer.press("a")
        self.assertIn("without a question", self.text(offer))
        self.assertIn("Can get lost", self.text(offer))
        offer.press("y")
        self.shown(offer).press("\x1b")
        self.assertEqual((offer.step, move.setting(), offer.closed), (Step.OFFER, move.ASK, False))
        self.shown(offer).press("a")
        for key in (RIGHT, "x"):
            self.shown(offer).press(key)
        self.assertIn("‹ auto ›", self.text(offer))
        self.assertIn("old tab too: yes", self.text(offer))
        self.shown(offer).press("y")
        self.turn(offer)
        self.here.assert_called_once_with(IDLE, "auto")
        self.close.assert_called_once_with(TAB, "plum")
        self.assertEqual((move.setting(), move.closes_tab()), (move.ALWAYS, True))
        self.assertIn("Its old tab is closed.", self.text(offer))

    def test_a_setting_that_cannot_be_saved_moves_nothing(self):
        offer = self.shown(self.offer())
        offer.press("a")
        with mock.patch.object(consent, "put", side_effect=OSError("read-only")):
            self.shown(offer).press("y")
        self.turn(offer)
        self.here.assert_not_called()
        self.assertIn("was not saved, and nothing moved: read-only", self.text(offer))

    def test_with_always_an_idle_session_moves_at_once_and_keeps_a_narrow_mode(self):
        move.always("auto", False)
        for started, mode in (("manual", "auto"), ("plan", "plan"), ("dontAsk", "dontAsk")):
            with self.subTest(started):
                self.here.reset_mock()
                self.look.return_value = idle = replace(IDLE, mode=started, mode_known=True)
                offer = self.offer()
                self.turn(offer)
                self.turn(offer)
                self.here.assert_called_once_with(idle, mode)
                self.close.assert_not_called()
                self.assertIn(f"It goes on in {mode} mode", self.text(offer))
        self.assertIn("[a] ask again", self.text(offer))
        self.shown(offer).press("a")
        self.assertEqual(move.setting(), move.ASK)

    def test_with_always_the_offer_still_comes_when_something_ends_or_it_works(self):
        move.always("manual", True)
        for seen in (replace(IDLE, lost=("1 running command",)), WORKS, move.Offer(OLD, "plum", why_not="it runs in a sandbox")):
            with self.subTest(seen.why_not):
                self.look.return_value = seen
                offer = self.shown(self.offer())
                self.turn(offer)
                self.assertEqual(offer.step, Step.OFFER)
        self.look.return_value = IDLE
        self.now += move_offer.AGAIN_AFTER
        self.turn(offer)
        self.here.assert_not_called()

    def test_the_old_tab_is_closed_only_by_a_key_and_only_when_it_can(self):
        offer = self.shown(self.offer())
        offer.press("y")
        self.shown(offer)
        self.assertIn("[x] close its old tab", self.text(offer))
        self.close.assert_not_called()
        offer.press("x")
        self.turn(offer)
        self.close.assert_called_once_with(TAB, "plum")
        self.assertIn("Its old tab is closed.", self.text(offer))
        for tab, stays, said in ((TAB, "a program runs in it", "stays open: a program runs in it"), (TAB, move_tab.GONE, "Its old tab is closed."), (None, None, "Close it by hand")):
            with self.subTest(said):
                self.close.reset_mock()
                self.find.return_value, self.stays.return_value = tab, stays
                offer = self.shown(self.offer())
                offer.press("y")
                self.shown(offer).press("x")
                self.turn(offer)
                self.assertIn(said, self.text(offer))
                self.assertNotIn("[x]", self.text(offer))
                self.close.assert_not_called()

    def test_a_tab_that_changed_before_the_key_stays_open(self):
        self.close.return_value = "a command runs in its background"
        offer = self.shown(self.offer())
        offer.press("y")
        self.shown(offer).press("x")
        self.turn(offer)
        self.assertIn("stays open: a command runs in its background", self.text(offer))

    def test_an_agent_cannot_move_a_session_through_the_cockpit(self):
        for name in move.tracker.AGENTS:
            with self.subTest(name), mock.patch.dict(os.environ, {name: "1"}):
                move.always("manual", True)
                offer = self.shown(self.offer())
                offer.press("y")
                self.turn(offer)
                self.assertIn("Only a person can move a session", self.text(offer))
        self.look.assert_not_called()
        self.here.assert_not_called()

    def test_only_a_claude_code_session_in_another_window_gets_the_offer(self):
        self.assertTrue(move_offer.is_outside(SESSION))
        for changes in ({"tool": "codex"}, {"tool": "copilot"}, {"kind": Kind.BACKGROUND}, {"kind": Kind.STARTED}, {"kind": Kind.UNKNOWN}, {"group": Group.STOPPED}, {"id": ""}):
            with self.subTest(changes):
                self.assertFalse(move_offer.is_outside(replace(SESSION, **changes)))


class Settings(Offers):
    def test_the_mode_for_always_is_manual_until_a_person_chooses(self):
        self.assertEqual((move.always_mode(IDLE), move.closes_tab()), ("manual", False))
        for value in ("bypassPermissions", "acceptEdits", True):
            consent.put(move.MODE, value)
            consent.put(move.CLOSES, "true")
            self.assertEqual((move.always_mode(IDLE), move.closes_tab()), ("manual", False))
        for mode in ("bypassPermissions", "plan", ""):
            with self.subTest(mode), self.assertRaises(ValueError):
                move.always(mode, False)
        self.assertEqual(move.setting(), move.ASK)
        consent.config_path().write_text("move_mode = [")
        self.assertEqual((move.always_mode(IDLE), move.closes_tab()), ("manual", False))


class Linked(unittest.TestCase):
    def test_a_link_is_read_again_only_a_few_times(self):
        new = replace(SESSION, id=NEW, kind=Kind.BACKGROUND, attach_id="66666666")
        others = [SESSION, replace(new, tool="codex"), replace(new, group=Group.STOPPED)]
        links = Links()
        with mock.patch.object(move, "came_from", side_effect=["", OLD]) as read:
            self.assertEqual(links.of([new, *others]), {})
            self.assertEqual(links.of([new, *others]), {NEW: OLD})
            self.assertEqual(links.of([new]), {NEW: OLD})
            self.assertEqual(read.call_count, 2)
        links = Links()
        with mock.patch.object(move, "came_from", return_value="") as read, contextlib.suppress(StopIteration):
            for _ in range(20):
                self.assertEqual(links.of([new]), {})
            self.assertEqual(read.call_count, move_offer.LINK_READS)


if __name__ == "__main__":
    unittest.main()
