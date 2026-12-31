import errno
import os
import select
import socket
import struct
from types import TracebackType

from steer_it import caller, seat, verifier

PEER_HANDLE = 77
NOT_IN_THIS_KERNEL = (errno.ENOPROTOOPT, errno.EINVAL, errno.EOPNOTSUPP)


class Peer:
    def __init__(self, connection: socket.socket) -> None:
        self.pid, self.user, _ = verifier.PEER.unpack(connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, verifier.PEER.size))
        self.began = seat.started(self.pid)
        self.handle: int | None = None
        self.gone = False
        try:
            (self.handle,) = struct.unpack("i", connection.getsockopt(socket.SOL_SOCKET, PEER_HANDLE, 4))
        except OSError as error:
            self.gone = error.errno not in NOT_IN_THIS_KERNEL

    def __enter__(self) -> Peer:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        if self.handle is not None:
            os.close(self.handle)
            self.handle = None

    def same(self) -> bool:
        return not self.gone and self.began is not None and seat.started(self.pid) == self.began and not (self.handle is not None and _ready(self.handle))


def _ready(handle: int) -> bool:
    poll = select.poll()
    poll.register(handle, select.POLLIN)
    return bool(poll.poll(0))


def of_a_person(peer: Peer) -> bool:
    return peer.user == os.getuid() and caller.is_cockpit(peer.pid) and caller.of(peer.pid).person and peer.same()
