import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steerly import cockpit, doctor, passkey_notice, passkeys, watch, webauthn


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
        self.state = self.root / "state" / "steerly" / "passkeys-known.json"
        self.notice = passkey_notice.Notice()

    def put(self, name, **more):
        passkeys.store(passkeys.folder(), entry(name, **more))

    def take(self, name):
        passkeys._file_of(passkeys.folder(), name.encode()).unlink()

    def seen(self):
        self.notice.refresh(0)
        return [(one["what"], webauthn.decode(one["id"]).decode()) for one in self.notice.changes]

    def warned(self):
        return [line for line in doctor._passkeys() if line.startswith("warning: passkey ")]

    def confirmed(self):
        self.seen()
        self.assertEqual(self.notice.confirm(), "passkey changes confirmed")
        self.assertEqual((self.seen(), self.notice.text, self.warned()), ([], "", []))

    def test_no_passkey_and_no_change_gives_no_notice_and_writes_nothing(self):
        self.assertEqual((self.seen(), self.notice.text, self.warned()), ([], "", []))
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
                self.assertEqual(self.notice.text, f"! {expected}")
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
        self.notice.confirm()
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
        self.assertIn("passkeys cannot be checked", self.notice.text)
        passkeys.folder().chmod(0o700)
        self.assertEqual(self.seen(), [])

    def test_a_memory_that_cannot_be_written_keeps_the_notice(self):
        self.put("plum")
        (self.root / "state").write_text("no folder")
        self.assertEqual(self.seen(), [("added", "plum")])
        self.assertIn("cannot be confirmed", self.notice.confirm())
        self.assertEqual(self.seen(), [("added", "plum")])

    def test_a_time_that_is_no_time_is_not_shown(self):
        self.put("plum", at="\x1b[2J 2026")
        self.seen()
        self.assertIn("registration time unknown", self.notice.text)
        self.assertNotIn("2026", self.notice.text)

    def test_many_changes_name_the_newest_two_and_the_count(self):
        for number in range(5):
            self.put(f"tree-{number}")
            self.seen()
        self.assertIn(webauthn.encode(b"tree-4")[:12], self.notice.text)
        self.assertIn("; 3 more: steerly doctor", self.notice.text)

    def test_the_notice_stays_above_the_keys_and_in_the_width(self):
        starter = watch.Starter(self.root)
        text = "! passkey added: abcdefghijkl..., registered 2026-12-17T14:08:03Z"
        for mode in ("", "menu"):
            starter.mode = mode
            for columns in (30, 60, 100):
                lines = watch._bottom(starter, [("p", "confirm passkeys"), *watch.COMMON_KEYS], columns, 24, text)
                self.assertTrue(lines[0].text.strip().startswith("! passkey added"))
                self.assertEqual(lines[0].style, cockpit.NEEDS_YOU)
                self.assertTrue(all(cockpit.width_of(line.text) <= columns for line in lines))


if __name__ == "__main__":
    unittest.main()
