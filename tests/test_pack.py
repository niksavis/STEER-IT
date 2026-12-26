import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from steer_it import pack_copy

ROOT = Path(__file__).resolve().parents[1]


def script():
    spec = importlib.util.spec_from_file_location("make_pack", ROOT / "scripts" / "make_pack.py")
    held = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(held)
    return held


class CommittedPack(unittest.TestCase):
    def setUp(self):
        self.made_by = script()
        self.manifest = json.loads((pack_copy.SOURCE / pack_copy.MANIFEST).read_text(encoding="utf-8"))

    def test_the_folder_holds_the_files_of_the_release_that_the_script_names(self):
        found = {path.relative_to(pack_copy.SOURCE).as_posix() for path in pack_copy.SOURCE.rglob("*") if path.is_file() and "__pycache__" not in path.parts}
        self.assertEqual(found - {pack_copy.MANIFEST}, {*self.manifest["files"]} - {"LICENSE"})
        self.assertEqual(self.manifest["basicly"], self.made_by.RELEASE.version)

    def test_each_tool_gets_all_skills_and_agents_and_the_licences(self):
        for tool, shape in pack_copy.TOOLS.items():
            with self.subTest(tool), tempfile.TemporaryDirectory() as name:
                folder = Path(name).resolve() / "copy"
                digest = pack_copy.make(tool, folder)
                self.assertEqual(pack_copy.faults(folder, digest), [])
                self.assertEqual({path.parent.name for path in folder.glob("skills/*/SKILL.md")}, {*self.made_by.SKILLS})
                self.assertEqual({path.stem for path in (folder / shape.agents).iterdir()}, {*self.made_by.AGENTS})
                self.assertTrue(all((folder / licence).is_file() for licence in pack_copy.LICENCES))


if __name__ == "__main__":
    unittest.main()
