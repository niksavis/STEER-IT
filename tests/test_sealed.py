import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from steer_it import sealed
from steer_it.session import SourceError

TEXT = b"the pear tree has 12 branches\n"


class Sealed(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.key = sealed.new_key()

    def seal(self, content=TEXT, key=""):
        return sealed.seal(content, key or self.key, self.folder, time.monotonic() + 30)

    def unseal(self, content, key=""):
        return sealed.unseal(content, key or self.key, self.folder, time.monotonic() + 30)

    def packed(self, content):
        home = self.folder / "packer"
        home.mkdir(mode=0o700, exist_ok=True)
        return subprocess.run(["gpg", "--homedir", str(home), "--no-options", "--batch", "--no-autostart", "--store"], input=content, capture_output=True, check=True).stdout

    def test_only_the_key_opens_what_it_locked(self):
        locked = self.seal()
        self.assertNotIn(b"pear", locked)
        self.assertEqual(self.unseal(locked), TEXT)
        self.assertIsNone(self.unseal(locked, sealed.new_key()))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_changed_cut_joined_or_never_locked_file_gives_no_text(self):
        locked, packed = self.seal(), self.packed(TEXT)
        for at in range(0, len(locked), 7):
            changed = bytearray(locked)
            changed[at] ^= 1
            self.assertIsNone(self.unseal(bytes(changed)), at)
        for name, content in {"cut": locked[:-1], "half": locked[: len(locked) // 2], "empty": b"", "plain": TEXT, "packed": packed, "packed first": packed + locked, "packed last": locked + packed, "twice": locked + locked, "packed and locked": self.seal(b"", sealed.new_key()) + locked}.items():
            with self.subTest(name):
                self.assertIsNone(self.unseal(content))

    def test_only_whole_status_lines_of_gpg_count(self):
        programs, words = self.folder / "bin", self.folder / "words"
        programs.mkdir()
        (programs / "gpg").write_text(f"#!/bin/sh\nwhile [ \"$1\" != --status-fd ]; do shift; done\ncat '{words}' > \"/proc/self/fd/$2\"\necho text\n")
        (programs / "gpg").chmod(0o700)
        good = "".join(f"[GNUPG:] {step} x\n" for step in sealed.PROOF)
        cases = {"whole": (good, b"text\n"), "no prefix": (good.replace("[GNUPG:] ", ""), None), "inside a name": (good.replace("\n", chr(0x2028)), None), "next line letter": (good.replace("\n", chr(0x85)), None)}
        with mock.patch.dict(os.environ, {"PATH": f"{programs}:{os.environ['PATH']}"}):
            for name, (said, given) in cases.items():
                with self.subTest(name):
                    words.write_text(said, encoding="utf-8")
                    self.assertEqual(self.unseal(b"x"), given)

    def test_a_small_file_that_grows_without_end_is_stopped(self):
        packed = self.packed(b"\0" * (sealed.MOST_BYTES * 3))
        self.assertLess(len(packed), 100_000)
        self.assertIsNone(self.unseal(packed))

    def test_a_key_has_120_random_bits_and_a_check_that_finds_each_single_mistake(self):
        self.assertEqual((sealed.RANDOM * 5, len(set(sealed.LETTERS)), len(self.key)), (120, 32, 28))
        self.assertNotEqual(sealed.new_key(), self.key)
        written = sealed.shown(self.key)
        self.assertEqual([len(part) for part in written.split("-")], [4] * 7)
        for words in (written, written.lower(), written.replace("-", " "), f"  {self.key} "):
            self.assertEqual(sealed.typed(words), self.key)
        fixed = "0123456789ABCDEFGHJKMNPQ"
        fixed += sealed._check(fixed)
        self.assertEqual(sealed.typed(fixed.replace("0", "o").replace("1", "l")), fixed)
        for at in range(len(fixed)):
            wrong = fixed[:at] + ("Z" if fixed[at] != "Z" else "Y") + fixed[at + 1 :]
            self.assertEqual(sealed.typed(wrong), "", at)
        for words in ("", fixed[:-1], fixed + "0", "U" * 28, "é" * 28):
            self.assertEqual(sealed.typed(words), "")

    def test_the_key_is_in_no_argument_and_no_variable_and_gpg_gets_only_the_random_part(self):
        real, seen = subprocess.run, []

        def watch(command, **given):
            seen.append((command, given["env"], os.read(os.dup(given["pass_fds"][0]), 100)))
            reader, writer = os.pipe()
            os.write(writer, seen[-1][2])
            os.close(writer)
            os.dup2(reader, given["pass_fds"][0])
            os.close(reader)
            return real(command, **given)

        with mock.patch.object(sealed.subprocess, "run", side_effect=watch):
            self.assertEqual(self.unseal(self.seal()), TEXT)
        self.assertEqual([fed for _, _, fed in seen], [self.key[: sealed.RANDOM].encode()] * 2)
        for command, env, _ in seen:
            for part in (self.key, self.key[: sealed.RANDOM], self.key[-sealed.CHECK :]):
                self.assertNotIn(part, "\n".join([*command, *env, *env.values()]))

    def test_no_helper_of_gpg_stays_after_a_run(self):
        self.unseal(self.seal())
        left = []
        for place in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                words = place.read_bytes()
            except OSError:
                continue
            if str(self.folder).encode() in words:
                left.append(words)
        self.assertEqual(left, [])

    def test_a_missing_or_silent_gpg_gives_an_error_and_no_text(self):
        with mock.patch.object(sealed.shutil, "which", return_value=None), self.assertRaisesRegex(SourceError, "gpg is missing"):
            self.seal()
        programs = self.folder / "bin"
        programs.mkdir()
        (programs / "gpg").write_text("#!/bin/sh\nexec sleep 20\n")
        (programs / "gpg").chmod(0o700)
        with mock.patch.dict(os.environ, {"PATH": f"{programs}:{os.environ['PATH']}"}), self.assertRaisesRegex(SourceError, "time was over"):
            sealed.seal(TEXT, self.key, self.folder, time.monotonic() + 0.5)
        (programs / "gpg").write_text("#!/bin/sh\ncat\nexit 2\n")
        with mock.patch.dict(os.environ, {"PATH": f"{programs}:{os.environ['PATH']}"}), self.assertRaisesRegex(SourceError, "could not encrypt"):
            self.seal()


if __name__ == "__main__":
    unittest.main()
