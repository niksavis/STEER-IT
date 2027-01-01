from steer_it import host_tab, own_proof


def stands(box: str, screen: host_tab.Screen, name: str) -> bool:
    if screen.typed != host_tab.HOLDS or screen.text is None or (line := host_tab.line_of(screen.text, name)) is None:
        return False
    plain, top, _, rest = host_tab._frame(screen.text, name)
    return not host_tab._stashed(plain, top) and not host_tab._doubts(plain, top, rest) and own_proof.is_left(box, line)
