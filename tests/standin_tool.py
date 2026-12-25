import json
import os
import re
import select
import signal
import sys
import tty
from pathlib import Path

TOOL, MODE, LOG, NAME = sys.argv[1], sys.argv[2], Path(sys.argv[3]), sys.argv[4]
MARK = chr(0x203A if TOOL == "codex" else 0x276F)
RULE = chr(0x2500) * 80
DOT = chr(0xB7)
WORDS = "please count the pears"
BEGIN, END = b"\x1b[200~", b"\x1b[201~"
HINTS = {"claude": 'Try "write a test"', "copilot": "", "codex": "Ask Codex to do anything"}
FOOTERS = {"claude": "  ? for shortcuts", "copilot": f" Interactive {DOT} Manual Approval {DOT} @ files", "codex": f"  model-x low {DOT} ~/orchard"}
WORKING = {"claude": f"  ? for shortcuts {DOT} esc to interrupt", "copilot": " Working ctrl+c interrupt", "codex": FOOTERS["codex"]}
BUSY_ABOVE = f"{chr(0x2022)} Working (3s {chr(0x2022)} esc to interrupt)"
MENU_ABOVE = f"{chr(0x2191)}{chr(0x2193)} choose {chr(0xB7)} enter select {chr(0xB7)} esc dismiss"
SEPARATOR = f"{chr(0x2500)} Worked for 2m 05s {chr(0x2500) * 40}"
LINK = f" {DOT} PR \x1b]8;id=1hbt623;https://example.com/pull/220\x1b\\#220\x1b]8;;\x1b\\"
DIALOG = ["Do you want to create probe.txt?", f"{MARK} 1. Yes", "  2. No", "", "Esc to cancel"]


class Tool:
    def __init__(self):
        self.text = "half a thou" if MODE == "typed" else ""
        self.dialog = MODE.startswith("permission") and MODE != "permission-at-paste"
        self.name = NAME

    def draw(self) -> None:
        lines = [FOOTERS[TOOL] if MODE == "footer-twice" else "banner of the stand-in", WORDS if MODE == "still-cursor" else BUSY_ABOVE if MODE == "works-above" else MENU_ABOVE if MODE == "menu-above" else SEPARATOR if MODE == "separator-above" else ""]
        shown = self.text
        if MODE == "folds" and self.text:
            count = self.text.count("\n")
            shown = f"[Pasted text #1 +{count} lines]" if TOOL == "claude" else f"[Paste #1 - {count + 1} lines]"
        first, *rest = shown.split("\n")
        hint = f"\x1b[2m{HINTS[TOOL]}\x1b[0m" if not shown else ""
        if not self.dialog or MODE in ("permission-over-box", "box-and-dialog-at-paste"):
            name = "plum" if MODE == "switches-at-paste" and self.text else self.name
            top = f"{chr(0x2500) * max(2, 74 - len(name))} {name} {chr(0x2500)}" if name else RULE
            lines += [top, f"{MARK} {first}{hint}", *(f"  {line}" for line in rest), RULE, (WORKING if self.works() else FOOTERS)[TOOL] + (LINK if MODE == "linked" else "")]
        if self.dialog:
            lines += DIALOG
        title = f"{chr(0x2839)} orchard" if self.works() and TOOL == "codex" else "orchard"
        sys.stdout.write(f"\x1b]2;{title}\x07\x1b[H\x1b[2J" + "\r\n".join(lines) + self.place([first, *rest]))
        sys.stdout.flush()

    def works(self) -> bool:
        return MODE == "works" or (MODE == "works-at-paste" and bool(self.text))

    def place(self, shown: list[str]) -> str:
        if MODE == "still-cursor":
            return "\x1b[4;3H"
        return "" if self.dialog else f"\x1b[{3 + len(shown)};{3 + len(shown[-1])}H"

    def paste(self, text: str) -> None:
        if self.dialog:
            write({"answered": text})
        elif MODE.endswith("dialog-at-paste") or MODE == "permission-at-paste":
            self.text, self.dialog = text, True
        elif MODE != "drops":
            self.text += text

    def key(self, key: str) -> None:
        if self.dialog:
            write({"answered": key})
        elif key == "\r" and MODE == "switches-at-enter":
            self.text, self.name = "", "plum"
        elif key == "\r":
            write({"message": self.text})
            self.text = ""
        else:
            self.text += key


def write(entry: dict[str, object]) -> None:
    with LOG.open("a") as file:
        file.write(json.dumps(entry) + "\n")


def main() -> None:
    tool = Tool()
    wake, ring = os.pipe()

    def opens(_signal: int, _frame: object) -> None:
        os.write(ring, b"x")

    def switches(_signal: int, _frame: object) -> None:
        os.write(ring, b"s")

    signal.signal(signal.SIGUSR1, opens)
    signal.signal(signal.SIGUSR2, switches)
    tty.setraw(0)
    sys.stdout.write("\x1b[?2004h")
    tool.draw()
    write({"pid": os.getpid()})
    held = b""
    while True:
        ready = select.select([0, wake], [], [])[0]
        if wake in ready:
            if os.read(wake, 1) == b"s":
                tool.name = "plum"
            else:
                tool.dialog = True
        if 0 in ready:
            held += os.read(0, 65536)
            while held:
                if held.startswith(BEGIN):
                    if END not in held:
                        break
                    pasted, _, held = held.removeprefix(BEGIN).partition(END)
                    tool.paste(re.sub(r"\r\n?", "\n", pasted.decode()))
                elif len(held) < len(BEGIN) and BEGIN.startswith(held):
                    break
                else:
                    tool.key(held[:1].decode(errors="replace"))
                    held = held[1:]
        tool.draw()


main()
