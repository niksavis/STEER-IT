import json
import os
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

from steer_it import bring, bring_kept, consent, entries, exchange_notice, goal_propose, idle, privacy, role_holder, seen, watch
from steer_it.session import state_folder

FULL = {"O1": bring.MOST_FROM_ONE}


class ExchangeNotice(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.names = {(4242, 7): "W1", (4243, 8): "W2"}
        tools = [{"name": "O1", "tool": "claude", "open": True}, {"name": "C1", "tool": "copilot", "open": True}, {"name": "C2", "tool": "copilot", "open": False}]
        for patch in (
            mock.patch.dict(os.environ, {"XDG_STATE_HOME": temp.name}),
            mock.patch.object(seen, "started", side_effect=lambda pid: dict(self.names.keys()).get(pid)),
            mock.patch.object(role_holder, "who", side_effect=lambda owner: {"name": self.names[owner]} if owner in self.names else None),
            mock.patch.object(entries, "every", return_value=(tools, [])),
            mock.patch.object(consent, "by_an_agent", return_value=False),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.notice = exchange_notice.Notice()

    def put(self, pid: int, began: int, *waits: str) -> Path:
        place = bring_kept.place((pid, began, "claude"))
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(json.dumps(asdict(bring.Kept(sent=dict.fromkeys(waits, FULL["O1"]), waits=waits))))
        return place

    def text(self, columns: int = 200) -> str:
        self.notice.refresh(0)
        return self.notice.shown(lambda text: watch._fits(columns, text))[0]

    def test_it_names_both_sessions_until_the_person_lets_them_go_on(self) -> None:
        self.assertEqual(self.text(), "")
        place = self.put(4242, 7, "O1")
        said = self.text()
        self.assertTrue(said.startswith("! W1 holds back new messages of O1: the limit of 20 "), said)
        self.assertEqual(self.notice.confirm(self.notice.held), exchange_notice.GOES_ON)
        kept = bring.Kept.of(json.loads(place.read_text()))
        self.assertEqual((kept.waits, kept.stopped(), self.text()), ((), set(), ""))

    def test_an_ended_session_and_a_damaged_file_are_not_named(self) -> None:
        self.put(4242, 6, "O1")
        self.put(99, 7, "O1")
        for name, text in (("4243-8", "no json"), ("a-b", "{}"), ("4242-7", json.dumps(asdict(bring.Kept(sent=FULL))))):
            (state_folder() / idle.BRING / f"{name}.json").write_text(text)
        self.assertEqual(self.text(), "")

    def test_the_key_lets_only_the_shown_sessions_go_on(self) -> None:
        places = [self.put(4242, 7, "O1"), self.put(4243, 8, "O1")]
        self.notice.refresh(0)
        text, shown = self.notice.shown(lambda text: "W2" not in text)
        self.assertTrue(text.endswith("; 1 more"), text)
        self.notice.confirm(shown)
        self.assertEqual([bring.Kept.of(json.loads(place.read_text())).waits for place in places], [(), ("O1",)])

    def test_a_coding_agent_lets_nothing_go_on(self) -> None:
        self.put(4242, 7, "O1")
        self.notice.refresh(0)
        with mock.patch.object(consent, "by_an_agent", return_value=True):
            self.assertIn("only the person", self.notice.confirm(self.notice.held))
        self.assertIn("O1", self.text())

    def test_the_name_of_a_copilot_session_shows_only_where_the_list_shows_it(self) -> None:
        self.put(4242, 7, "C1", "O1")
        for shows, words in ((False, "of a copilot session (name not shown in this terminal), O1:"), (True, "of C1, O1:")):
            with self.subTest(shows), mock.patch.object(privacy, "_shows_all", return_value=shows):
                self.assertIn(words, self.text())

    def test_the_line_stays_within_its_rows_in_a_narrow_window(self) -> None:
        self.put(4242, 7, "O1")
        self.put(4243, 8, "O1")
        said = self.text(80)
        self.assertLessEqual(len(watch._bottom([], 80, said)), watch.NOTICE_LINES + 1)

    def test_it_stands_below_a_passkey_line_without_a_key_and_waits_for_one_with_a_key(self) -> None:
        self.put(4242, 7, "O1")
        self.notice.refresh(0)
        change = {"what": "added", "id": "", "key": "", "at": ""}
        for passkeys, keys in ((("! passkeys cannot be checked", []), 1), (("! passkey added", [change]), 0)):
            with self.subTest(passkeys=passkeys), mock.patch.object(watch.passkey_notice.Notice, "shown", return_value=passkeys):
                noticed, confirmable, held_back, holding, _ = watch._notices(watch.passkey_notice.Notice(), self.notice, goal_propose.Notice(), 200)
                self.assertEqual(((noticed, confirmable), len(holding), "W1 holds back" in held_back), (passkeys, keys, bool(keys)))
