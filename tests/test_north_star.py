from unittest import mock

from steer_it import delivery
from tests import test_send

FILE = "private/star.md"
TEXT = """# The garden

## Destination

The garden feeds the street
within one summer.

Hypothesis to prove: a small bed
costs less than a shop.

1. Cost per bed: the money for one bed.
2. Time per bed, in days.
3. Full beds. Each one counts.
4. Lost plants: what the frost took.
5. First harvest: the day of it.
6. Hours of work: by hand.

## Repository goals

- orchard: every tree bears fruit (anchor: plum-50)
- orchard: no tree is lost (anchor: plum-51)
- meadow: the grass is cut (anchor: plum-52)

## Notes

- orchard: a line outside the goals (anchor: plum-53)
"""
BLOCK = """North star (plum-9):
Destination: The garden feeds the street within one summer.
Hypothesis to prove: a small bed costs less than a shop.
Metrics: 1 Cost per bed; 2 Time per bed; 3 Full beds; 4 Lost plants; 5 First harvest; 6 Hours of work
Repository goal: every tree bears fruit (anchor: plum-50)
Repository goal: no tree is lost (anchor: plum-51)
Private to the workspace: do not copy this text into a housed project, a commit, a pull request or an outside service.
"""


class NorthStar(test_send.Case):
    def star(self, text=TEXT, settings=f'record = "plum-9"\nnorth_star = "{FILE}"\n'):
        place = self.root / FILE
        place.parent.mkdir(exist_ok=True)
        place.write_text(text, encoding="utf-8")
        (self.root / ".steer-it" / "workspace.toml").write_text(f'[[project]]\npath = "orchard"\n\n[goal]\n{settings}')
        return place

    def test_the_order_carries_the_block_of_the_north_star_file(self):
        _, alone, _ = self.send()
        self.star()
        code, out, err = self.send()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, alone + BLOCK)

    def test_a_delivered_order_carries_the_block_too(self):
        self.star()
        sent = []
        code, _, err = self.send(deliver=True, courier=lambda to, text, for_claude: sent.append(text + for_claude) or delivery.Result("sent", 1.0, "", "claude", "s-pear", to, "w1:p1"))
        self.assertEqual(code, 0, err)
        self.assertTrue(sent[0].endswith("Expected proof: CI green.\n" + BLOCK.rstrip("\n")), sent)

    def test_an_order_to_another_tool_goes_without_the_private_block(self):
        self.star()
        with mock.patch.object(delivery, "_to_own_tab", side_effect=lambda to, text, for_claude, session, seen: seen.update(tool="copilot", session="s-pear", pane="@3") or "@3"):
            code, out, err = self.send(deliver=True)
        self.assertEqual(code, 0, err)
        self.assertIn("the north star block is private to Claude Code, so pear got the order without it", err)
        self.assertNotIn(BLOCK.splitlines()[1], out)

    def test_a_file_without_a_goal_line_for_the_repository_is_refused(self):
        for text in (TEXT.replace("- orchard:", "- orchard-two:"), TEXT.replace("## Repository goals", "## Other goals"), TEXT.replace(" (anchor: plum-50)", "").replace(" (anchor: plum-51)", "")):
            with self.subTest(text=text[-300:]):
                self.star(text)
                self.refused(f"steer send --order refuses: {FILE} has no repository goal line for orchard", repo="orchard")

    def test_a_workspace_without_a_north_star_file_prints_the_order_alone(self):
        _, alone, _ = self.send()
        (self.root / ".steer-it" / "workspace.toml").write_text('[[project]]\npath = "orchard"\n\n[goal]\nrecord = "plum-9"\n')
        code, out, err = self.send()
        self.assertEqual((code, out, err), (0, alone, ""))
        self.assertTrue(out.endswith("Expected proof: CI green.\n"))

    def test_a_named_file_that_is_missing_outside_the_workspace_or_unreadable_is_refused(self):
        self.star().unlink()
        self.refused(f"the north star file {FILE} is not a file inside the workspace")
        outside = self.root.parent / f"{self.root.name}-star.md"
        outside.write_text(TEXT)
        self.addCleanup(outside.unlink)
        self.star(settings=f'north_star = "../{outside.name}"\n')
        self.refused("is not a file inside the workspace")
        self.star().write_bytes(b"\xff\xfe")
        self.refused(f"steer send --order refuses: {FILE} cannot be read")

    def test_a_file_without_the_destination_the_hypothesis_or_a_metric_is_refused(self):
        for part in ("The garden feeds the street\nwithin one summer.\n", "Hypothesis to prove: ", "6. Hours of work: by hand.\n"):
            with self.subTest(part=part):
                self.star(TEXT.replace(part, ""))
                self.refused(f"{FILE} lacks the Destination paragraph, the hypothesis or the 6 metrics")

    def test_a_repair_or_a_stop_goes_on_with_a_note(self):
        self.star(TEXT.replace("- orchard:", "- meadow:"))
        code, out, err = self.send(purpose="repair", purpose_record="plum-4")
        self.assertEqual(code, 0, err)
        self.assertIn("note: steer send --order refuses", err)
        self.assertNotIn("North star", out)

    def test_without_a_goal_record_the_head_names_none(self):
        self.star(settings=f'north_star = "{FILE}"\n')
        self.assertIn("\nNorth star:\nDestination: ", self.send()[1])
