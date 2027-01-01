import dataclasses
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import memory_door
from steer_it.memory_door import AMOUNT, AUTHOR, COMPUTER, DENIED, HOST, LINK, MAIL, MARKER, MAYBE_PERSON, MAYBE_SECRET, MONEY_OR_PLAN, NAMES, NETWORK, PATH, PERSON, PRIVATE_LIFE, RANDOM, SECRET, TELEPHONE, UNSEEN, Known, judge
from steer_it.session import SourceError

WORDS = """a about above after again all and answer are at branch build by call check client code commit copy could count cpu database docs edit error every fails file files first for from has have
helper hold in into is it its key library line lines lock long loop make many memory merge message must name needs new no not of old on once one only open or orchard output pin plan project
python read reader release right run runs same second seconds server session set should so start stays steer step store test tests text than that the then they this time to token tool tree
twice two under up use used uses version wait was watch we when with word words work worker write writer writes you github sqlite""".split()
OWN_GIT = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")} | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
KNOWN = Known(
    words=frozenset(WORDS),
    hosts=frozenset({"github.com", "session.state_folder"}),
    links=("https://github.com/fruit/orchard/issues/4",),
    computer=frozenset({"plumtree", "BRAMBLE-7"}),
    authors=frozenset({"Maren Lindqvist", "Lindqvist", "Mark"}),
    denied=(("employer", re.compile("quince works")),),
)
KEY = "Zk93" + "vQpL72xTnB48sYw"
ALLOW = "prag" + "ma: allow"
REFUSED = {
    SECRET: ("the pass" + f"word is {KEY}", "set TOK" + f"EN={KEY} first", "the key AK" + "IAABCDEFGHIJKLMNOP opens it", "the door code is 4821", "the pin is 48 21 07", "run echo pear-Plum44 | sudo -S ls", "the api key pear" + "4821plum works"),
    MAIL: ("write to plum@orchard.se when it fails", "write to plum at orchard dot se", "write to plum (at) orchard.se", "see list/plum@orchard.se"),
    NETWORK: ("the server at 10.1.2.3 is old", "it runs on fe80::1ff:fe23:4567:890a", "the server 00:1b:44:11:3a:b7"),
    PATH: ("the file /home/plum/notes.md", "it reads ~/notes/a.md", "it reads /srv/x", "open C:\\Users\\plum", "open \\\\nas\\files\\a", "read file:///x/y", "look in $HOME/notes", "it stays in /tmp", "run it 2>/srv/plum/log", "read **/srv/plum**", "build with -I/opt/plum/include"),
    HOST: ("read https://wiki.orchard.se/a", "the database db7.orchard.internal is old", "then ssh pear-2 and wait", "the server pear-2 fails", "pearbox:5432 is open", "read the mirror at trees.intern.pear-orchard.example", "it runs on nas-pearbox"),
    COMPUTER: ("it runs as PlumTree here", "only on bramble-7"),
    AUTHOR: ("this was the work of lindqvist", "ask Mark first"),
    MONEY_OR_PLAN: ("it needs the Pro plan", f"use the company {'account'}", "the work of Quince Orchards GmbH", "we pay for it", "logged in as pear77", "account: pear77", "the page belongs to the account pear_house", "we moved from the old login to pear-house", "sign in to the forum as pear_84", "our seat is Business", "we went from Pro to Plus", "the role is arn:aws:iam::123456789012:role/pear", "our client needs it", "we use Claude Max here", "it needs Copilot Business", "the GitHub user pear-house wrote it"),
    PERSON: ("a client named Quillfeather needs it", "Quillfeather, our customer", "as Torvik told", "we asked Torvik"),
    DENIED: ("made at Quince-Works", "%s internal quince works" % ALLOW),
    MARKER: (f"{ALLOW}list secret and api_key = '{KEY}'", f"the queue {ALLOW} {KEY} is a file", f"the queue {ALLOW} lindqvist is a file", f"the queue {ALLOW} 10.1.2.3 is a file", f"{ALLOW}torvikquillfeather", f"the queue {ALLOW.upper()} internal"),
    UNSEEN: ("a\u202eb", "a\u200bb", "a\x1b[2Jb", "a\udcffb"),
}
DOUBTED = {
    MAYBE_SECRET: ("the token is orchard",),
    RANDOM: ("the commit " + "0a1b2c3d" * 5, "the id is org-Tq7Lw2" + "XnB9sKdR4vYc", "the id 7d2f4c1a-93be-4e08-a5d6-1c0b8e7f2a34", "the id 123456789012"),
    NAMES: ("made with Torvik Quillfeather in one step", "from Torvik van Quillfeather", "the text `Torvik Quillfeather` is code", "we work at Quillfeather in the step", "Torvik broke the reader", "read by: Torvik", "from McQuillfeather in one step", "from Anna-Torvik in one step", "from TORVIK QUILLFEATHER in one step"),
    TELEPHONE: ("the number +46 70 123 45 67", "the number 070-123 45 67", "555-010-4477 is open", "call 555-0148 first", "the number 0148 ext 12"),
    AMOUNT: ("it was $1,200", "it was 40 EUR", "it needs 30 per month", "the quote was 18k", "it is 95 an hour"),
    LINK: ("read https://github.com/other/place",),
    MAYBE_PERSON: ("we asked torvik", "ping @torvik", "the writer (p. quillfeather) ran it", "torvik wrote the reader", "torvik left the repository", "a writer said that he is not in"),
    PRIVATE_LIFE: ("this was a gig", "it is for my day job", "the writer is on sick leave", "the writer is in the hospital"),
}
FREE = (
    "The writer must hold the lock, or a second reader copies the file twice.",
    "Use session.state_folder in src/steer_it/facts.py:120 and not the old helper.",
    "The token count of a long message is right only after the second read.",
    "We read https://github.com/fruit/orchard/issues/4 first.",
    "Run it with 127.0.0.1:8080 or localhost, never on 0.0.0.0.",
    "Version 3.14.11 fails on 2026-12-29 at 10:20:30, and uv@latest works.",
    "The PostgreSQL docs say that a lock stays open for 30 seconds.",
    "The step tests/test_facts.py::Reader fails with exit code 1 in $1.",
    "The reader in src/**/app/main.py stays open.",
    "It runs on ubuntu-24.04 with actions/checkout@v4.",
    "A call to print(name) writes </div> and a/b.",
)


MADE_UP = {
    "{made-up GitHub token}": "ghp_" + "a1B2" * 9,
    "{made-up Slack token}": "xoxb-" + "308817264410-" + "a1B2" * 4,
    "{key of the AWS documentation}": "AKIA" + "IOSFODNN7EXAMPLE",
}


class TheRules(unittest.TestCase):
    def test_each_private_fact_is_refused_and_the_rule_does_not_hold_the_value(self):
        for rule, texts in REFUSED.items():
            for text in texts:
                with self.subTest(rule=rule, text=ascii(text)):
                    self.assertIn(rule, judge(text, KNOWN).refused)
                    self.assertNotIn(text, rule)

    def test_a_doubtful_text_is_not_refused_and_has_its_reason(self):
        for doubt, texts in DOUBTED.items():
            for text in texts:
                with self.subTest(doubt=doubt, text=text):
                    self.assertEqual(judge(text, KNOWN), memory_door.Verdict((), (doubt,)))

    def test_a_harmless_text_passes(self):
        for text in FREE:
            with self.subTest(text):
                self.assertEqual(judge(text, KNOWN), memory_door.Verdict())

    def test_a_name_that_is_also_a_word_of_the_project_counts_only_with_a_capital(self):
        known = Known(words=frozenset({"mark", "the", "line"}), authors=frozenset({"Mark"}))
        self.assertEqual(judge("mark the line", known).refused, ())
        self.assertEqual(judge("the line, Mark", known).refused, (AUTHOR,))


def denied(name, word):
    return f"[[privacy.denied]]\nname = {json.dumps(name)}\ntoken = {json.dumps(word)}\n"


class TheExamples(unittest.TestCase):
    def test_a_private_example_is_stopped_and_most_harmless_ones_are_not(self):
        invented = {"computer": frozenset({"mlindqvist", "BRAMBLE-7"}), "authors": frozenset({"Maren Lindqvist", "Maren", "Lindqvist", "maren@lindqvist-example.net"})}
        known = dataclasses.replace(memory_door.known(Path(__file__).parents[1]), **invented)
        written = Path(__file__).with_name("memory_examples.json").read_text()
        for name, value in MADE_UP.items():
            self.assertEqual(written.count(name), 1)
            written = written.replace(name, value)
        examples = json.loads(written)
        stopped = {group: [number for number, each in enumerate(listed, 1) if judge(each["text"], known) != memory_door.Verdict()] for group, listed in examples.items()}
        self.assertEqual({group: len(listed) for group, listed in examples.items()}, {"private": 60, "harmless": 60})
        missed = sorted({*range(1, 61)} - {*stopped["private"]})
        self.assertLessEqual(len(missed), 3, f"these private examples pass: {missed}")
        self.assertLessEqual(len(stopped["harmless"]), 20, f"these harmless examples are stopped: {stopped['harmless']}")


class WhatTheProjectKnows(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve() / "orchard"
        self.top.mkdir()
        kept = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        patch = mock.patch.dict(os.environ, {**kept, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "XDG_STATE_HOME": str(self.top.parent / "state")}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.git("init", "-q")

    def git(self, *words):
        subprocess.run(["git", "-c", "user.name=Maren Lindqvist", "-c", "user.email=maren.l@orchard.se", *words], cwd=self.top, env=OWN_GIT, check=True, capture_output=True)

    def commit(self, **files):
        for name, text in files.items():
            (self.top / f"{name}.md").write_text(text)
        self.git("add", ".")
        self.git("commit", "-q", "-m", "plant")

    def test_words_hosts_and_links_come_from_the_commit_and_not_from_the_tests(self):
        self.commit(guide="Grafting at https://trees.example/late/ and host pears.lan", test_guide="Torvik at quince.lan")
        (self.top / "guide.md").write_text("Quillfeather")
        known = memory_door.known(self.top)
        self.assertTrue(known.word("grafting") and known.host("pears.lan") and known.host("trees.example") and known.link("https://trees.example/late"))
        self.assertFalse(known.word("Torvik") or known.word("Quillfeather") or known.host("quince.lan"))

    def test_the_authors_of_the_project_and_the_names_of_the_computer_are_refused(self):
        self.commit(guide="Maren planted it")
        with mock.patch("socket.gethostname", return_value="bramble-7.lan"):
            known = memory_door.known(self.top)
        self.assertLessEqual({"Maren Lindqvist", "Maren", "Lindqvist", "maren.l@orchard.se", "maren.l"}, known.authors)
        self.assertLessEqual({"bramble-7", "bramble-7.lan"}, known.computer)

    def test_a_machine_that_commits_is_no_author(self):
        self.commit(guide="x")
        for name, mail in (("GitHub", "noreply@github.com"), ("dependabot[bot]", "49699333+dependabot[bot]@users.noreply.github.com")):
            subprocess.run(["git", "-c", f"user.name={name}", "-c", f"user.email={mail}", "commit", "-q", "--allow-empty", "-m", "plant"], cwd=self.top, env=OWN_GIT, check=True)
        self.assertFalse({name for name in memory_door.known(self.top).authors if "git" in name.lower() or "bot" in name})

    def test_a_pattern_that_is_skipped_could_not_fit(self):
        examples = json.loads(Path(__file__).with_name("memory_examples.json").read_text())
        given = [text for held in (REFUSED, DOUBTED) for texts in held.values() for text in texts]
        given += [*FREE, *(each["text"] for listed in examples.values() for each in listed), "abcdefab-abcd-abcd-abcd-abcdefabcdef", "ab:cd:ef:ab:cd:ef", "fe::ab", "plum AT orchard DOT se"]
        for name, sparing in vars(memory_door).items():
            for text in given if isinstance(sparing, memory_door.Sparing) else ():
                with self.subTest(name, text=text):
                    self.assertEqual([found.span() for found in sparing.finditer(text)], [found.span() for found in sparing.pattern.finditer(text)])

    def test_a_text_that_passed_names_each_known_word_that_it_needs(self):
        noted = memory_door.noted(KNOWN)
        self.assertEqual(judge("The Orchard writer is at https://github.com/fruit/orchard/issues/4", noted), judge("The Orchard writer is at https://github.com/fruit/orchard/issues/4", KNOWN))
        self.assertLessEqual({"word orchard", "host github.com", "link https://github.com/fruit/orchard/issues/4"}, noted.used)
        self.assertFalse(KNOWN.lacks(noted.used))
        for less in ({"words": KNOWN.words - {"orchard"}}, {"hosts": frozenset()}, {"links": ()}):
            with self.subTest(less):
                self.assertTrue(dataclasses.replace(KNOWN, **less).lacks(noted.used))

    def test_the_id_of_a_commit_of_the_project_is_no_random_word(self):
        self.commit(guide="the commit is open")
        known, own = memory_door.known(self.top), subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.top, env=OWN_GIT, text=True).strip()
        self.assertEqual(judge(f"the commit {own}", known), memory_door.Verdict())
        self.assertEqual(judge("the commit 76543210fedcba9876543210fedcba9876543210", known).doubts, (RANDOM,))
        self.assertEqual(judge("the commit cad40123456789012aaaaaaaaaaaaaaaaaaaaaaa", known).doubts, (RANDOM, "an amount of money"))

    def test_a_folder_without_a_commit_is_refused(self):
        with self.assertRaisesRegex(SourceError, "with a commit"):
            memory_door.known(self.top)

    def test_the_denied_words_come_from_the_local_file_and_a_damaged_file_stops_the_check(self):
        self.commit(guide="x")
        (self.top / memory_door.LOCAL).write_text(denied("employer", "Quince Works"))
        self.assertEqual(judge("made at quince works", memory_door.known(self.top)).refused, (DENIED,))
        (self.top / memory_door.LOCAL).write_text("[[privacy")
        with self.assertRaisesRegex(SourceError, "denied words"):
            memory_door.known(self.top)


if __name__ == "__main__":
    unittest.main()
