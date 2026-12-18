import importlib.util
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from steerly.session import SourceError, ledger_write

STATES = ("working", "done", "blocked", "needs-decision")
RECORD = re.compile(r"[a-z][a-z0-9]*-[a-z0-9]+(?:\.[0-9]+)*")
SCANNER = Path(".basicly/core/hooks/secret-scan.py")
SENT_NOTHING = "Sent nothing. Send this report to the Orchestrator."


def write(record: str, state: str, summary: str, recommend: str | None) -> int:
    try:
        text = report_text(record, state, summary, recommend, time.gmtime())
        root = _root()
        ledger_write(root)
        _check(text, _scanner(root))
        _add(record, text)
    except (SourceError, OSError) as error:
        print(f"steer-it: {error}", file=sys.stderr)
        return 1
    print(f"{text}\n{SENT_NOTHING}")
    return 0


def report_text(record: str, state: str, summary: str, recommend: str | None, moment: time.struct_time) -> str:
    if not RECORD.fullmatch(record):
        raise SourceError(f"the record id {record!r} is not PREFIX-ID. Run: steer-it report steerly-cb7so --state working --summary TEXT")
    if state not in STATES:
        raise SourceError(f"the state {state!r} is not one of {', '.join(STATES)}")
    if not summary.strip():
        raise SourceError("give the report a summary: --summary TEXT")
    if state == "needs-decision" and not (recommend or "").strip():
        raise SourceError("a needs-decision report names the option you recommend: --recommend TEXT")
    lines = [f"[report {time.strftime('%Y-%m-%dT%H:%M:%SZ', moment)}] Report on {record}: {state}.", summary.strip()]
    if recommend and recommend.strip():
        lines.append(f"Recommended: {recommend.strip()}")
    return "\n".join(lines)


def _check(text: str, scan: Callable[[str], str | None]) -> None:
    if str(Path.home()) in text:
        raise SourceError("the report names your home folder; a record must not hold it. Write the path without it")
    for line in text.splitlines():
        if rule := scan(line):
            raise SourceError(f"the secret scanner flags this report ({rule}); reword it, then run steer-it report again")


def _root() -> Path:
    found = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if found.returncode != 0:
        raise SourceError("steer-it report runs inside the repository that holds the record. Change to it and run it again")
    return Path(found.stdout.strip())


def _scanner(root: Path) -> Callable[[str], str | None]:
    path = root / SCANNER
    spec = importlib.util.spec_from_file_location("steerly_secret_scan", path) if path.is_file() else None
    if spec is None or spec.loader is None:
        raise SourceError(f"{SCANNER} is missing in this repository, so STEER-IT cannot check the report for secrets. Install the basicly hooks, then run it again")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.rule_hit


def _add(record: str, text: str) -> None:
    try:
        done = subprocess.run(
            ["basicly", "tracker", "write", "--", "comments", "add", record, text],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise SourceError("basicly is not on PATH. Install basicly, then run steer-it report again") from None
    if done.returncode != 0:
        said = (done.stderr or done.stdout).strip().splitlines()
        raise SourceError(f"basicly tracker write did not save the report: {said[-1] if said else f'exit {done.returncode}'}")
