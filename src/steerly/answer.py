import sys

REFUSED = (
    "steerly answer refuses: no command of this user can answer a permission prompt, "
    "because an agent of the same user could run it too. "
    "Answer the prompt with your phone on the passkey page of the steerly server. "
    "That page is not built yet, so the prompt stays open."
)


def run(request: str, allow: bool = False, deny: bool = False) -> int:
    print(REFUSED, file=sys.stderr)
    return 1
