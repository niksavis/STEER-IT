import unittest
from dataclasses import replace
from pathlib import Path

from steer_it import engine, privacy, tab_name
from steer_it.session import Group, Session


class Names(unittest.TestCase):
    def test_a_session_without_a_name_is_named_after_its_tool_and_folder(self):
        self.assertEqual(tab_name.of(Path("/work/orchard")), "codex orchard")
        self.assertEqual(tab_name.of(Path("/")), "codex")

    def test_a_taken_name_gets_the_next_free_number(self):
        self.assertEqual(tab_name.free("codex orchard", {"fig"}), "codex orchard")
        self.assertEqual(tab_name.free("codex orchard", {"codex orchard", "codex orchard 2"}), "codex orchard 3")
        self.assertEqual(tab_name.free("fig", {"fig", "fig-3"}), "fig-2")

    def test_a_long_name_keeps_its_number_inside_the_length_of_a_tab_name(self):
        first = tab_name.of(Path("/work") / ("plum" * 20))
        taken = {first}
        for _ in range(12):
            taken.add(tab_name.free(first, taken))
        self.assertEqual(len({engine.printable(name) for name in taken}), 13)

    def test_only_a_made_name_loses_its_folder_for_others(self):
        session = Session(Group.WAITING, "codex", "secret", "orchard", "", None, id="secret", tab="@3", tab_name="codex orchard 2")
        for shown in (privacy.hide([session])[0][0], privacy.hide([replace(session, tool="copilot")])[0][0]):
            self.assertEqual((shown.name, shown.tab_name), ("codex", "codex"))
            self.assertNotIn("orchard", repr(shown))
        self.assertEqual(privacy.hide([replace(session, tab_name="pear")])[0][0].name, "pear")

    def test_each_later_tab_with_a_shared_name_gets_a_number_that_no_tab_has(self):
        self.assertEqual(tab_name.doubled(["codex", "fig", "codex", "codex-2", "codex"]), {2: "codex-3", 4: "codex-4"})
        self.assertEqual(tab_name.doubled(["codex", "fig"]), {})
        self.assertEqual(tab_name.doubled(["fig", "fig-2"], {"fig"}), {0: "fig-3"})


if __name__ == "__main__":
    unittest.main()
