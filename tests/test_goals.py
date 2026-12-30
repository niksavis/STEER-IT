import fcntl
import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from steer_it import bundle, goal, goal_yes, goals
from steer_it.session import SourceError

PERSON, AGENT = "operator", "agent:claude-code"
clock = itertools.count(1)


def event(title="Orchard", action=goals.STARTS, **fields):
    given = {"goal": goals.new_goal(), "text": f"{title} gives fruit", "since": "2026-12-01", "id": goals.new_yes(), **fields}
    return goals.checked(goals.Event(action=action, title=title, **given))


class Store:
    def __init__(self, notes=(), writer=PERSON):
        self.records = {"acme-1": list(notes)} if notes else {}
        self.writer, self.dies_after, self.mask = writer, None, lambda text: text

    def every(self):
        return [{"record": name, "fields": {"labels": [goals.LABEL]}, "status": "deferred"} for name in self.records] + [{"record": "acme-9", "fields": {"title": "a task"}}]

    def create(self):
        name = f"acme-{len(self.records) + 1}"
        self.records[name] = []
        return name

    def show(self, name):
        return {"comment_log": list(self.records[name])}

    def comment(self, name, text):
        if self.dies_after is not None:
            if self.dies_after == 0:
                raise SourceError("the store is away")
            self.dies_after -= 1
        self.records[name].append(entry(self.mask(text), self.writer))

    @property
    def notes(self):
        return [one for held in self.records.values() for one in held]

    @property
    def written(self):
        return [one["text"] for one in self.notes if goals.is_event(one["text"])]


def entry(text, writer=PERSON):
    return {"text": text, "writer": writer, "at": f"2026-12-29T10:00:00.{next(clock):06}Z"}


def told(*events, writer=PERSON):
    return [entry(goals.note(one), writer) for one in events]


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.root = self.base / "acme"
        self.root.mkdir()
        person = {name: value for name, value in os.environ.items() if name not in goal_yes.MARKERS}
        patch = mock.patch.dict(os.environ, {**person, "XDG_STATE_HOME": str(self.base / "state")}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def finish(self, store):
        return goal_yes.finish(self.root, lambda root: store)

    def folder(self):
        return next((self.base / "state").rglob(goal_yes.FOLDER))


class OneHistory(unittest.TestCase):
    def test_a_note_comes_back_as_it_was_said(self):
        first = event("Obstgärten ✓", parent="0123456789ab", project="orchard", next="ten trees", records=("plum-4", "plum-4.2"), by="terminal")
        found = goals.joined(told(first)).goals[0]
        self.assertEqual(found.now.said, first.said)
        self.assertEqual((found.state, found.is_split, found.now.writer), (goals.RUNNING, False, PERSON))

    def test_each_earlier_text_can_still_be_read_newest_first(self):
        first = event(records=("plum-4",))
        second = goals.changed(goals.joined(told(first)).goals[0], goals.CHANGES, "more trees", "cockpit", text="Orchard gives more", records=("plum-4", "plum-5"))
        third = goals.changed(goals.joined(told(first, second)).goals[0], goals.REACHES, "all picked", "cockpit")
        found = goals.joined(told(first, second, third)).goals[0]
        self.assertEqual([one.id for one in found.events], [third.id, second.id, first.id])
        self.assertEqual((found.state, found.before(found.events[1]).text), (goals.REACHED, "Orchard gives fruit"))
        self.assertEqual(goals.differences(first, second), [("Goal", "Orchard gives fruit", "Orchard gives more"), ("Named tasks", "plum-4", "plum-4, plum-5")])

    def test_two_computers_change_one_goal_and_both_texts_stay(self):
        first = event()
        start = goals.joined(told(first)).goals[0]
        here, there = (goals.changed(start, goals.CHANGES, "why", "cockpit", text=text) for text in ("here", "there"))
        found = goals.joined(told(first, here, there)).goals[0]
        self.assertEqual({one.text for one in found.versions}, {"here", "there"})
        with self.assertRaisesRegex(SourceError, "two versions"):
            goals.changed(found, goals.STOPS, "why", "cockpit")
        chosen = goals.settled(found, next(one for one in found.versions if one.text == "here"), "it is right", "cockpit")
        after = goals.joined(told(first, here, there, chosen)).goals[0]
        self.assertEqual((after.is_split, after.now.text), (False, "here"))

    def test_a_late_change_of_the_version_not_chosen_shows_again(self):
        first = event()
        start = goals.joined(told(first)).goals[0]
        here, there = (goals.changed(start, goals.CHANGES, "why", "cockpit", text=text) for text in ("here", "there"))
        both = goals.joined(told(first, here, there)).goals[0]
        chosen = goals.settled(both, next(one for one in both.versions if one.text == "here"), "it is right", "cockpit")
        later = goals.changed(goals.joined(told(first, there)).goals[0], goals.CHANGES, "why", "cockpit", text="there, later")
        found = goals.joined(told(first, here, there, chosen, later)).goals[0]
        self.assertEqual({one.text for one in found.versions}, {"here", "there, later"})

    def test_an_agent_changes_nothing_and_names_nothing(self):
        first = event()
        second = goals.changed(goals.joined(told(first)).goals[0], goals.STOPS, "enough", "cockpit")
        found = goals.joined([*told(first), *told(second, writer=AGENT)])
        self.assertEqual((found.goals[0].state, found.goals[0].is_split, len(found.ignored)), (goals.RUNNING, False, 1))
        self.assertNotIn(second.key, found.keys)

    def test_one_yes_counts_once_and_two_texts_of_one_yes_are_two_versions(self):
        first = event()
        self.assertEqual(len(goals.joined(told(first, first)).goals[0].events), 1)
        self.assertEqual(len(goals.joined(told(first, replace(first, text="another"))).goals[0].versions), 2)

    def test_events_that_name_each_other_hide_no_goal(self):
        one, two = event(), event()
        ring = (replace(one, previous=two.id), replace(two, goal=one.goal, previous=one.id))
        self.assertEqual(len(goals.joined(told(*ring)).goals[0].versions), 2)

    def test_a_changed_or_newer_note_is_counted_as_not_read(self):
        text = goals.note(event())
        broken = [text.replace("fruit", "stones"), text.replace("event 1", "event 2"), text[:-1]]
        self.assertEqual((goals.joined(map(entry, broken)).unreadable, goals.joined(map(entry, broken)).goals), (3, ()))
        self.assertEqual(goals.joined([entry("a comment of a person")]).unreadable, 0)
        half = text.replace("Orchard", "\\ud800")
        self.assertEqual([(len(found.goals), found.unreadable) for found in [goals.joined([entry(half), entry(text)])]], [(1, 1)])

    def test_parts_and_projects_are_found_by_their_goal(self):
        top = event("Acme")
        part, own = event("Trees", parent=top.goal), event("Orchard", project="orchard")
        found = goals.joined(told(part, own, top))
        self.assertEqual([[one.now.title for one in some] for some in (found.workspace, found.below(top.goal), found.of("orchard"))], [["Acme"], ["Trees"], ["Orchard"]])

    def test_what_cannot_be_a_goal_is_refused_with_its_reason(self):
        for fields, why in (
            ({"title": " "}, "a title and a text"),
            ({"title": "a" * 61}, "at most 60"),
            ({"text": "a" * 2001}, "at most 2000"),
            ({"records": ("../x",)}, "no task id"),
            ({"records": tuple(f"plum-{one}" for one in range(21))}, "at most 20"),
            ({"since": "today"}, "needs a day"),
            ({"project": "../x"}, "no project name"),
            ({"action": goals.STOPS}, "say why"),
        ):
            with self.subTest(why=why), self.assertRaisesRegex(SourceError, why):
                event(**fields)


class NoYesIsLost(Case):
    def test_a_yes_goes_into_the_store_once_and_the_file_goes_away(self):
        store, events = Store(), [event("Acme"), event("Orchard", project="orchard")]
        goal_yes.keep(self.root, events)
        self.assertEqual(self.finish(store), [])
        self.assertEqual(self.finish(store), [])
        self.assertEqual(store.written, [goals.note(one) for one in events])
        self.assertEqual([one["text"] for one in store.notes].count(goal_yes.STANDING), 1)
        self.assertEqual(goal_yes.waiting(self.root), [])

    def test_a_kill_between_the_yes_and_the_store_loses_nothing(self):
        said = event("Acme")
        goal_yes.keep(self.root, [said])
        kept = goal_yes.waiting(self.root)
        shown = goals.joined([], kept[0].shown()).goals[0]
        self.assertEqual((shown.now.text, shown.now.waits), (said.text, goal_yes.NOT_YET))
        self.assertEqual(self.finish(store := Store()), [])
        self.assertEqual(goals.joined(store.notes).goals[0].now.waits, "")

    def test_a_take_over_that_stops_in_the_middle_is_finished_later(self):
        store, events = Store(), [event(f"Part {number}") for number in range(4)]
        goal_yes.keep(self.root, events)
        store.dies_after = 3
        self.assertEqual([one.why for one in self.finish(store)], ["the store is away"])
        self.assertEqual(len(store.written), 2)
        store.dies_after = None
        with mock.patch.dict(os.environ, {"AI_AGENT": "plum"}):
            self.assertEqual(len(self.finish(store)), 1)
        self.assertEqual(len(store.written), 2)
        self.assertEqual(self.finish(store), [])
        self.assertEqual(store.written, [goals.note(one) for one in events])

    def test_two_cockpits_store_one_yes_once(self):
        goal_yes.keep(self.root, [event()])
        store = Store()
        with (self.folder() / goal_yes.LOCK).open("w") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            self.assertEqual(len(self.finish(store)), 1)
            with self.assertRaisesRegex(SourceError, "stores this change now"):
                goal_yes.discard(self.root, goal_yes.waiting(self.root)[0], lambda root: store)
        self.assertEqual(store.written, [])
        self.assertEqual(self.finish(store), [])
        self.assertEqual(len(store.written), 1)

    def test_an_agent_event_with_the_same_text_does_not_end_the_wait(self):
        said = event()
        goal_yes.keep(self.root, [said])
        store = Store(told(said, writer=AGENT))
        self.assertEqual(self.finish(store), [])
        self.assertEqual(len(store.written), 2)
        self.assertEqual(len(goals.joined(store.notes).goals), 1)

    def test_a_text_that_the_store_changed_is_not_written_again_and_again(self):
        goal_yes.keep(self.root, [event()])
        store = Store()
        store.mask = lambda text: text.replace("fruit", "<redacted>")
        for _ in range(3):
            self.assertEqual([one.why for one in self.finish(store)], [goal_yes.ALTERED])
        self.assertEqual(len(store.written), 1)
        goal_yes.discard(self.root, goal_yes.waiting(self.root)[0], lambda root: store)
        self.assertEqual(goal_yes.waiting(self.root), [])

    def test_a_change_that_the_store_took_or_may_have_taken_is_not_discarded(self):
        first, second = event(), event("The hay is dry")
        kept = goal_yes.keep(self.root, [first, second])
        gone = Store()
        gone.every = mock.Mock(side_effect=SourceError("no answer"))
        for store, why in ((Store([*told(first), *told(second)]), goal_yes.IN_THE_STORE), (gone, goal_yes.NOT_KNOWN)):
            with self.subTest(why=why), self.assertRaisesRegex(SourceError, why):
                goal_yes.discard(self.root, kept, lambda root, store=store: store)
            self.assertEqual(len(goal_yes.waiting(self.root)), 1)
        goal_yes.discard(self.root, kept, lambda root: Store(told(first)))
        self.assertEqual(goal_yes.waiting(self.root), [])

    def test_a_kept_file_that_cannot_be_read_stays_and_is_named(self):
        goal_yes.keep(self.root, [event()])
        file = next(self.folder().glob("*.json"))
        file.write_text(json.dumps({"root": str(self.root), "v": goal_yes.FORMAT + 1, "at": "", "notes": []}))
        self.assertIn("cannot be read", self.finish(Store())[0].why)
        self.assertTrue(file.exists())

    def test_a_half_written_yes_of_a_killed_run_goes_away(self):
        goal_yes.keep(self.root, [event()])
        old, young, other = (self.folder() / name for name in (f".{'a' * 32}.json.part", f".{'b' * 32}.json.part", ".notes.json.part"))
        for file in (old, young, other):
            file.write_text("half")
        for file in (old, other):
            os.utime(file, (1, 1))
        self.finish(Store())
        self.assertEqual([file.exists() for file in (old, young, other)], [False, True, True])

    def test_the_yes_of_another_workspace_is_left_alone(self):
        other = self.base / "other"
        other.mkdir()
        goal_yes.keep(other, [event()])
        self.assertEqual((self.finish(store := Store()), store.written), ([], []))
        self.assertEqual(len(goal_yes.waiting(other)), 1)

    def test_no_agent_says_yes(self):
        for name in goal_yes.MARKERS:
            with self.subTest(name), mock.patch.dict(os.environ, {name: "1"}), self.assertRaisesRegex(SourceError, "only a person"):
                goal_yes.keep(self.root, [event()])
        self.assertEqual(goal_yes.waiting(self.root), [])

    def test_each_marker_of_the_task_store_is_known(self):
        code = "import sys; sys.path.insert(0, sys.argv[1]); import writers; print(*writers.AGENT_MARKERS, writers.CLAUDE_CODE_MARKER)"
        done = subprocess.run([sys.executable, "-B", "-c", code, str(bundle.part("tracker"))], capture_output=True, text=True, check=True)
        self.assertLessEqual(set(done.stdout.split()), set(goal_yes.MARKERS))


class BeforeTheQuestion(Case):
    def fits(self, *events, scan=lambda line: None):
        goal_yes.fits(events, scan)

    def test_a_text_is_measured_as_it_is_stored(self):
        self.fits(event(text="a" * 2000))
        self.fits(event(text="é" * 1500))
        with self.assertRaisesRegex(SourceError, r"'Orchard' is \d+ bytes too long"):
            self.fits(event(text="é" * 2000))

    def test_a_text_that_the_store_would_change_is_refused(self):
        with self.assertRaisesRegex(SourceError, "a path of this computer"):
            self.fits(event(text="see /home/" + "plum/notes"))
        with self.assertRaisesRegex(SourceError, "does not show"):
            self.fits(event(text="turn\u202e back"))
        with self.assertRaisesRegex(SourceError, "secret scanner"):
            self.fits(event(), scan=lambda line: "made-up-rule")

    def test_each_text_that_the_person_reads_is_checked_as_it_is(self):
        hides, elsewhere = "a helper\x1b[3A\x1b[J", "/mnt" + "/plum/notes"
        for name in goals.LONGEST:
            first = "Orchard\n" if name == "text" else ""
            for value, why in ((hides, "does not show"), (first + elsewhere, "a path of this computer"), (f'{first}{"pass" + "word"} = "made-up-plum-9"', "a secret")):
                with self.subTest(name=name, why=why), self.assertRaisesRegex(SourceError, why):
                    self.fits(event(**{name: value}))
            with self.subTest(name=name), self.assertRaisesRegex(SourceError, "secret scanner"):
                self.fits(event(**{name: "made-up"}), scan=lambda line: "made-up-rule" if line == "made-up" else None)
            if name != "text":
                with self.subTest(name=name), self.assertRaisesRegex(SourceError, "in one line"):
                    self.fits(event(**{name: "one\ntwo"}))
        with self.assertRaisesRegex(SourceError, "proposed_by has 101 characters"):
            event(proposed_by="a" * 101)


class RealStore(Case):
    def test_a_goal_comes_back_from_a_real_task_store(self):
        environment = {"PATH": os.environ["PATH"], "HOME": str(self.base)}
        for words in (("init", "-q"), ("config", "user.name", "made-up"), ("config", "user.email", "made-up@example.invalid"), ("config", "basicly.holder", "dev-plum")):
            subprocess.run(["git", *words], cwd=self.root, env=environment, check=True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.base / "vault.git")], env=environment, check=True)
        with mock.patch.dict(os.environ, environment, clear=True):
            subprocess.run(bundle.tracker("vault-init", "--vault", str(self.base / "vault.git"), "--prefix", "acme", "--yes"), cwd=self.root, check=True, capture_output=True)
            first = event("Obstgärten", records=("plum-4",))
            goal_yes.keep(self.root, [first])
            self.assertEqual(goal_yes.finish(self.root), [])
            found = goals.read(self.root)
            self.assertEqual((found.goals[0].now.said, found.unreadable), (first.said, 0))
            self.assertEqual(goal.Ledger(self.root).deferred()[0]["status"], "deferred")
