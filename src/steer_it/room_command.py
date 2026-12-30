import shlex
import sys

from steer_it import caller, room, room_notice
from steer_it.move import _answer
from steer_it.session import SourceError


def run(name: str, hours: int, messages: int, end: bool) -> int:
    try:
        if not (caller.find().person and sys.stdin is not None and sys.stdin.isatty()):
            raise SourceError(f"only a person in a terminal gives or ends the room of a session. Run it in a terminal yourself: steer mail room {shlex.quote(name)}{' --end' if end else ''}")
        if end:
            print(f"The room of {name} ended: {room_notice.NORMAL}." if room.end(name) else f"{name} has no room.")
            return 0
        room.checked(name, hours, messages)
        if _answer(f"{room_notice.asks(name, hours, messages)} [y] yes  [n] no  ") not in ("y", "yes"):
            print("Nothing changed.")
            return 0
        print(room_notice.given(room.give(name, hours, messages)))
    except (SourceError, OSError, ValueError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0
