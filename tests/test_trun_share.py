import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "trun_share.py"


def entry(at, content):
    return json.dumps({"timestamp": at, "message": {"content": content}})


def transcript(commands):
    lines = []
    for number, command in enumerate(commands):
        tool = f"t{number}"
        lines.append(entry("2026-12-10T08:00:00Z", [{"type": "tool_use", "id": tool, "name": "Bash", "input": {"command": command}}]))
        lines.append(entry("2026-12-10T08:00:01Z", [{"type": "tool_result", "tool_use_id": tool}]))
    return "\n".join(lines) + "\n"


def counts(commands):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "worker.jsonl"
        path.write_text(transcript(commands), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "2026-12-10", "2026-12-11T00:00:00+00:00", str(path)],
            capture_output=True, text=True, check=True,
        )
    return json.loads(result.stdout.splitlines()[-1].removeprefix("total "))


class TrunShare(unittest.TestCase):
    def test_trun_after_a_cd_counts_as_trun(self):
        self.assertEqual(counts(["cd stockroom; trun -a 120 -- ./check.sh"])["bash_trun"], 1)

    def test_trun_after_and_or_a_pipe_counts_as_trun(self):
        self.assertEqual(counts(["cd x && trun -- ls", "ls | trun -- cat", "./trun -- ls"])["bash_trun"], 3)

    def test_a_command_without_trun_does_not_count(self):
        result = counts(["git status", "echo trun", "strun -- ls"])
        self.assertEqual((result["bash"], result["bash_trun"]), (3, 0))


if __name__ == "__main__":
    unittest.main()
