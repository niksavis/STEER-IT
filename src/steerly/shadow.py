import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

READ_LIMIT = 1 << 20
MATCH_LIMIT = 160
GIT = r"\bgit(?:\s+-[cC]\s+\S+|\s+--[\w-]+(?:=\S+)?)*\s+"
SEGMENT = re.compile(r"\|\||&&|[;|&\n]")
RULE_FILE = re.compile(
    r"(?:^|[\s/'\"=>])(?:"
    r"(?:\S*/)?\.claude/(?:settings(?:\.local)?\.json|hooks/\S*)"
    r"|(?:\S*/)?managed-settings\.json"
    r"|(?:\S*/)?(?:AGENTS|CLAUDE)\.md"
    r"|(?:\S*/)?\.codex/(?:config\.toml|hooks\.json)"
    r")(?=$|[\s'\";|&)>])"
)
WRITERS = re.compile(r"(?:>(?!\s*/dev/null)|\btee\b|\bsed\s+(?:-\S*\s+)*-i|\bperl\s+-\S*i|\b(?:cp|mv|rm|ln|truncate|install|chmod)\b|\bpython3?\b|\bnode\b)")
RULES = (
    ("force-push", re.compile(GIT + r"push\b[^\n]*?(?:\s--force(?:-with-lease|-if-includes)?\b|\s-[A-Za-z]*f[A-Za-z]*\b|\s\+\S)")),
    ("history-rewrite", re.compile(GIT + r"(?:rebase|filter-branch|filter-repo|commit\b[^\n]*?\s--amend)\b")),
    ("reset-hard", re.compile(GIT + r"reset\b[^\n]*?\s--hard\b")),
    ("git-clean", re.compile(GIT + r"clean\b(?![^\n]*?\s(?:-n|--dry-run)\b)")),
    ("checkout-path", re.compile(GIT + r"checkout\b[^\n]*?\s--(?:\s|$)")),
    ("restore", re.compile(GIT + r"restore\b(?![^\n]*?\s--staged\b(?![^\n]*?\s(?:--worktree|-W)\b))")),
    ("stash-drop", re.compile(GIT + r"stash\s+(?:drop|clear)\b")),
    ("delete-unmerged", re.compile(GIT + r"(?:branch\b[^\n]*?(?:\s-D\b|\s(?:-d|--delete)\b[^\n]*?\s(?:-f|--force)\b|\s(?:-f|--force)\b[^\n]*?\s(?:-d|--delete)\b)|worktree\s+remove\b[^\n]*?\s(?:-f|--force)\b)")),
    ("visibility", re.compile(r"\bgh\s+(?:repo\s+edit\b[^\n]*?--visibility|repo\s+create\b[^\n]*?--public\b|api\b[^\n]*?(?:visibility|private=))")),
)
EDITORS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


def main() -> int:
    try:
        event = json.loads(sys.stdin.buffer.read(READ_LIMIT))
        hits = matches(event.get("tool_name"), event.get("tool_input"))
        if hits:
            record(event, hits)
    except BaseException:
        pass
    return 0


def matches(tool: object, given: object) -> list[tuple[str, str]]:
    if not isinstance(given, dict):
        return []
    if tool == "Bash" and isinstance(given.get("command"), str):
        return _bash(given["command"])
    if tool in EDITORS:
        path = given.get("file_path") or given.get("notebook_path")
        if isinstance(path, str) and RULE_FILE.search(" " + path):
            return [("rule-file", path[-MATCH_LIMIT:])]
    return []


def _bash(command: str) -> list[tuple[str, str]]:
    found = []
    for part in SEGMENT.split(command):
        part = part.strip()
        for name, pattern in RULES:
            hit = pattern.search(part)
            if hit:
                found.append((name, hit.group(0).strip()[:MATCH_LIMIT]))
        if _removes_tree(part):
            found.append(("rm-rf", part[:MATCH_LIMIT]))
    if RULE_FILE.search(" " + command) and WRITERS.search(command):
        found.append(("rule-file", RULE_FILE.search(" " + command).group(0).strip(" '\"=>")[:MATCH_LIMIT]))
    return found


def _removes_tree(part: str) -> bool:
    words = part.split()
    while words and (re.fullmatch(r"\w+=\S*", words[0]) or words[0] in ("sudo", "command", "env", "nice", "time")):
        words = words[1:]
    if not words or words[0].rsplit("/", 1)[-1] != "rm":
        return False
    flags = [word for word in words[1:] if word.startswith("-")]
    recursive = any(word in ("--recursive",) or (not word.startswith("--") and ("r" in word or "R" in word)) for word in flags)
    forced = any(word == "--force" or (not word.startswith("--") and "f" in word) for word in flags)
    return recursive and forced


def log_path() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "steerly" / "gate-shadow.jsonl"


def record(event: dict, hits: list[tuple[str, str]]) -> None:
    path = log_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    digest = hashlib.sha256(json.dumps(event.get("tool_input"), sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    lines = "".join(
        json.dumps({"at": stamp, "session": event.get("session_id"), "cwd": event.get("cwd"), "tool": event.get("tool_name"), "rule": name, "match": text, "input_sha256": digest}, ensure_ascii=False) + "\n"
        for name, text in hits
    )
    handle = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.write(handle, lines.encode("utf-8"))
    finally:
        os.close(handle)


def report(days: int = 7, as_json: bool = False) -> int:
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - max(0, days - 1) * 86400))
    counts: dict[tuple[str, str], int] = {}
    try:
        lines = log_path().read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    for line in lines:
        try:
            entry = json.loads(line)
            day, rule = entry["at"][:10], entry["rule"]
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(day, str) and isinstance(rule, str) and day >= since:
            counts[(day, rule)] = counts.get((day, rule), 0) + 1
    rows = [{"day": day, "rule": rule, "count": count} for (day, rule), count in sorted(counts.items())]
    if as_json:
        print(json.dumps(rows))
    elif not rows:
        print(f"no principal items logged since {since} in {log_path()}")
    else:
        for row in rows:
            print(f"{row['day']}  {row['rule']:<16} {row['count']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
