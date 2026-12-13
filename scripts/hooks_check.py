import os
import subprocess
import sys
from pathlib import Path

STAGES = ("pre-commit", "commit-msg", "post-commit", "post-merge", "pre-push")
LAUNCHER = "# basicly Lefthook launcher"
STUB = "call_lefthook"
REPAIR = "move each lefthook stub out of the hooks folder, then run basicly hooks-build; never run lefthook run or lefthook install by hand"


def hooks_folder() -> Path:
    found = subprocess.run(["git", "rev-parse", "--git-path", "hooks"], capture_output=True, text=True, check=True)
    return Path(found.stdout.strip()).resolve()


def problems(folder: Path) -> list[str]:
    found = []
    for stage in STAGES:
        hook = folder / stage
        text = hook.read_text(errors="replace") if hook.is_file() else ""
        if LAUNCHER not in text.splitlines()[:3]:
            found.append(f"{stage}: not the basicly launcher")
        elif os.name != "nt" and not os.access(hook, os.X_OK):
            found.append(f"{stage}: the basicly launcher is not executable, so git skips it")
        original = folder / f"{stage}.basicly-original"
        if original.is_file() and STUB in original.read_text(errors="replace"):
            found.append(f"{stage}.basicly-original: a lefthook stub that the launcher would run as a foreign hook")
    return found


def main(argv: list[str]) -> int:
    folder = Path(argv[0]) if argv else hooks_folder()
    found = problems(folder)
    for problem in found:
        print(f"hooks check: {folder.name}/{problem}", file=sys.stderr)
    if found:
        print(f"hooks check: {REPAIR}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
