import sys

REFUSED = (
    "steer-it answer refuses: no command of this user can answer a permission prompt, "
    "because an agent of the same user could run it too. "
    "Answer it with your passkey on the page of the STEER-IT server, http://localhost:8799/ "
    "unless the [page] port of the STEER-IT config sets another port. "
    "The prompt stays open until you answer it there."
)


def run(request: str, allow: bool = False, deny: bool = False) -> int:
    print(REFUSED, file=sys.stderr)
    return 1
