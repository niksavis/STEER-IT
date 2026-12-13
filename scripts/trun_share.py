import json
import re
import sys
from datetime import datetime
from pathlib import Path

DAY = sys.argv[1]
UNTIL = datetime.fromisoformat(sys.argv[2])
LONG = 5.0
SHELL = re.compile(r"\$\(?\s*`\s*([^`]*)|\$\(\s*['\"]([^'\"]*)")
BASH_IN_CODE = re.compile(r"Bash\(\s*\{\s*command\s*:\s*['\"`]([^'\"`]*)")


def when(entry):
    return datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00"))


PARTS = re.compile(r"&&|\|\||[;|\n]")


def is_trun(command):
    return any(part.strip().split(" ", 1)[0] in ("trun", "./trun") for part in PARTS.split(command))


def measure(path):
    uses = {}
    counts = {"bash": 0, "bash_trun": 0, "bash_long": 0, "bash_long_trun": 0, "repl_shell": 0, "repl_trun": 0, "repl_long_shell": 0, "repl_long_trun": 0}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not str(entry.get("timestamp", "")).startswith(DAY) or entry.get("isSidechain") or when(entry) >= UNTIL:
            continue
        content = (entry.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                uses[block.get("id")] = (block.get("name"), block.get("input") or {}, when(entry))
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in uses:
                name, data, start = uses.pop(block["tool_use_id"])
                long = (when(entry) - start).total_seconds() > LONG
                if name == "Bash":
                    trun = is_trun(str(data.get("command", "")))
                    counts["bash"] += 1
                    counts["bash_trun"] += trun
                    counts["bash_long"] += long
                    counts["bash_long_trun"] += long and trun
                elif name == "REPL":
                    code = str(data.get("code", ""))
                    commands = [a or b for a, b in SHELL.findall(code)] + BASH_IN_CODE.findall(code)
                    trun = sum(is_trun(command) for command in commands)
                    counts["repl_shell"] += len(commands)
                    counts["repl_trun"] += trun
                    if long:
                        counts["repl_long_shell"] += len(commands)
                        counts["repl_long_trun"] += trun
    return counts


total = {}
for name in sys.argv[3:]:
    path = Path(name)
    counts = measure(path)
    label = path.parent.name.rpartition("-development")[2].lstrip("-") or "root"
    print(label, path.stem[:8], json.dumps(counts))
    for key, value in counts.items():
        total[key] = total.get(key, 0) + value
print("total", json.dumps(total))
