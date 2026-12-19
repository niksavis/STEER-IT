import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cockpit, doctor, passkey_notice, passkeys, start_panel, watch, webauthn


def entry(name, pem="fig", at="2026-12-17T14:08:03Z"):
    return {"id": webauthn.encode(name.encode()), "alg": passkeys.ES256, "curve": "P-256", "pem": f"-----BEGIN PUBLIC KEY-----\n{pem}\n", "registered_at": at}


class PasskeyNotice(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        changes = {"XDG_CONFIG_HOME": str(self.root / "config"), "XDG_STATE_HOME": str(self.root / "state")}
        patch = mock.patch.dict(os.environ, changes)
        patch.start()
        self.addCleanup(patch.stop)
        self.state = self.root / "state" / "steer-it" / "passkeys-known.json"
        self.notice = passkey_notice.Notice()

    def put(self, name, **more):
        passkeys.store(passkeys.folder(), entry(name, **more))

    def text(self, columns=200):
        return self.notice.shown(lambda text: watch._fits(columns, text))[0]

    def take(self, name):
        passkeys._file_of(passkeys.folder(), name.encode()).unlink()

    def seen(self):
        self.notice.refresh(0)
        return [(one["what"], webauthn.decode(one["id"]).decode()) for one in self.notice.changes]

    def warned(self):
        return [line for line in doctor._passkeys() if line.startswith("warning: passkey ")]

    def confirmed(self):
        self.seen()
        self.assertEqual(self.notice.confirm(self.notice.changes), "passkey changes confirmed")
        self.assertEqual((self.seen(), self.text(), self.warned()), ([], "", []))

    def test_no_passkey_and_no_change_gives_no_notice_and_writes_nothing(self):
        self.assertEqual((self.seen(), self.text(), self.warned()), ([], "", []))
        self.assertFalse(self.state.exists())

    def test_each_change_shows_in_cockpit_and_doctor_until_the_person_confirms_it(self):
        def replace():
            self.take("plum")
            self.put("plum", pem="lime")

        for word, change in (("added", lambda: self.put("plum")), ("replaced", replace), ("removed", lambda: self.take("plum"))):
            with self.subTest(word=word):
                change()
                for _ in range(2):
                    self.assertEqual(self.seen(), [(word, "plum")])
                expected = f"passkey {word}: {webauthn.encode(b'plum')}..., registered 2026-12-17T14:08:03Z"
                self.assertEqual(self.text(), f"! {expected}")
                self.assertEqual(len(self.warned()), 1)
                self.assertIn(expected, self.warned()[0])
                self.confirmed()

    def test_doctor_shows_a_change_that_no_cockpit_saw_and_saves_nothing(self):
        self.put("plum")
        self.assertEqual(len(self.warned()), 1)
        self.assertFalse(self.state.exists())

    def test_a_moved_folder_with_a_new_passkey_shows_both_changes(self):
        self.put("plum")
        self.confirmed()
        passkeys.folder().rename(self.root / "lost")
        self.put("pear")
        self.assertEqual(self.seen(), [("removed", "plum"), ("added", "pear")])

    def test_a_passkey_that_came_and_went_stays_in_the_notice(self):
        self.put("plum")
        self.seen()
        self.take("plum")
        self.assertEqual(self.seen(), [("added", "plum"), ("removed", "plum")])
        self.assertEqual(len(self.warned()), 2)

    def test_confirm_takes_only_what_was_shown(self):
        self.put("plum")
        self.seen()
        self.put("pear")
        passkey_notice.Notice().refresh(0)
        self.notice.confirm(self.notice.changes)
        self.assertEqual(self.seen(), [("added", "pear")])

    def test_a_lost_or_broken_memory_shows_each_passkey_again(self):
        self.put("plum")
        self.confirmed()
        good = json.loads(self.state.read_text())
        odd = {"known": good["known"], "changes": [{"what": "added", "id": "\x1b[2J", "key": "", "at": ""}]}
        for broken in ("", "[]", "{", json.dumps(odd)):
            with self.subTest(broken=broken):
                self.state.write_text(broken)
                self.assertEqual(self.seen(), [("added", "plum")])
                self.confirmed()

    def test_a_folder_that_cannot_be_checked_is_a_notice_and_no_removal(self):
        self.put("plum")
        self.confirmed()
        passkeys.folder().chmod(0o755)
        self.notice.refresh(0)
        self.assertEqual(self.notice.changes, [])
        self.assertIn("passkeys cannot be checked", self.text())
        passkeys.folder().chmod(0o700)
        self.assertEqual(self.seen(), [])

    def test_a_memory_that_cannot_be_written_keeps_the_notice(self):
        self.put("plum")
        (self.root / "state").write_text("no folder")
        self.assertEqual(self.seen(), [("added", "plum")])
        self.assertIn("cannot be confirmed", self.notice.confirm(self.notice.changes))
        self.assertEqual(self.seen(), [("added", "plum")])

    def test_a_time_that_is_no_time_is_not_shown(self):
        self.put("plum", at="\x1b[2J 2026")
        self.seen()
        self.assertIn("registration time unknown", self.text())
        self.assertNotIn("2026", self.text())

    def test_a_change_that_happens_again_is_the_newest_and_needs_its_own_confirmation(self):
        self.put("plum")
        self.confirmed()
        self.take("plum")
        self.seen()
        old = self.notice.changes
        self.put("plum")
        self.seen()
        self.take("plum")
        self.assertEqual(self.seen(), [("added", "plum"), ("removed", "plum")])
        self.notice.confirm(old)
        self.assertEqual(self.seen(), [("added", "plum"), ("removed", "plum")])

    def test_only_changes_that_fit_on_the_screen_can_be_confirmed(self):
        for name in ("plum", "pear"):
            self.put(name)
            self.seen()
        for columns, count in ((20, 0), (45, 1), (100, 2)):
            with self.subTest(columns=columns):
                text, shown = self.notice.shown(lambda text, columns=columns: watch._fits(columns, text))
                self.assertEqual([webauthn.decode(one["id"]) for one in shown], [b"pear", b"plum"][:count])
                self.assertEqual("; 1 more" in text, count < 2)
        self.notice.confirm(self.notice.shown(lambda text: watch._fits(45, text))[1])
        self.assertEqual(self.seen(), [("added", "plum")])

    def test_odd_key_files_crash_nothing_and_show(self):
        self.put("plum")
        self.confirmed()
        for name, pem in (("pear", chr(0xD800)), ("", "fig")):
            with self.subTest(name=name):
                self.put(name, pem=pem)
                self.assertEqual(self.seen(), [("added", name)])
                self.confirmed()
        deep = passkeys.folder() / f"{'0' * 64}.json"
        deep.write_text("[" * 200_000)
        self.notice.refresh(0)
        self.assertIn("passkeys cannot be checked", self.text())
        self.assertIn("cannot read", doctor._passkeys()[0])

    def test_many_changes_name_the_newest_two_and_the_count(self):
        for number in range(5):
            self.put(f"tree-{number}")
            self.seen()
        self.assertIn(webauthn.encode(b"tree-4")[:12], self.text())
        self.assertIn("; 3 more", self.text())

    def test_the_notice_stays_above_the_keys_and_in_the_width(self):
        starter = watch.Starter(self.root)
        text = "! passkey added: abcdefghijkl..., registered 2026-12-17T14:08:03Z"
        for panel in (None, start_panel.Panel(self.root, [])):
            starter.panel = panel
            for columns in (30, 60, 100):
                lines = watch._bottom(starter, [("p", "confirm passkeys"), *watch.COMMON_KEYS], columns, 24, text)
                self.assertTrue(lines[0].text.strip().startswith("! passkey added"))
                self.assertEqual(lines[0].style, cockpit.NEEDS_YOU)
                self.assertTrue(all(cockpit.width_of(line.text) <= columns for line in lines))


if __name__ == "__main__":
    unittest.main()
