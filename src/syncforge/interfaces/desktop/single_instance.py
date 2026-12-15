"""One SyncForge window at a time, per user (milestone 09 l).

The first SyncForge holds ``app.lock`` next to the catalog (``QLockFile``: a lock left
by a crash, whose process is gone, is taken over) and listens on a local socket. A
second SyncForge started by hand does not open: it connects, the first one shows its
window and closes the connection, then the second one quits. Started with Windows
(``--hidden``) while one already runs, it just quits.
"""

import getpass
import re
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

LOCK_FILE = "app.lock"
SHOW = b"show\n"
_WAIT_MS = 1000


def server_name() -> str:
    """Per user: two people on one computer each have their own SyncForge."""
    user = re.sub(r"[^A-Za-z0-9_.-]", "_", getpass.getuser()) or "user"
    return f"SyncForge-{user}"


def ask_to_show(name: str, *, attempts: int = 5) -> bool:
    """Tell the SyncForge already running to show its window. ``False``: no answer."""
    for _ in range(attempts):
        socket = QLocalSocket()
        socket.connectToServer(name)
        if socket.waitForConnected(_WAIT_MS):
            socket.write(SHOW)
            socket.flush()
            socket.waitForBytesWritten(_WAIT_MS)
            # Wait for the answer (the running one closes the connection), not for ever.
            if socket.state() is not QLocalSocket.LocalSocketState.UnconnectedState:
                socket.waitForDisconnected(_WAIT_MS)
            return True
    return False


class SingleInstance(QObject):
    """Held by the SyncForge that runs; ``on_show`` is called when another one starts."""

    def __init__(self, folder: Path, name: str | None = None) -> None:
        super().__init__()
        folder.mkdir(parents=True, exist_ok=True)
        self.name = name or server_name()
        self._lock = QLockFile(str(folder / LOCK_FILE))
        self._lock.setStaleLockTime(0)  # stale only when its process is gone
        self._server: QLocalServer | None = None
        self.on_show: Callable[[], object] | None = None
        self.shown = 0

    def acquire(self) -> bool:
        """``True``: this one runs; ``False``: another SyncForge already does."""
        if not self._lock.tryLock(0):
            return False
        QLocalServer.removeServer(self.name)  # a socket file left by a crash (macOS, Linux)
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        server.newConnection.connect(self._connected)
        server.listen(self.name)
        self._server = server
        return True

    def _connected(self) -> None:
        """A connection is the request itself: on Windows the bytes of a client that
        quits at once may never be read, so nothing waits for them."""
        server = self._server
        if server is None:
            return
        while server.hasPendingConnections():
            socket = server.nextPendingConnection()
            socket.disconnected.connect(socket.deleteLater)
            socket.disconnectFromServer()  # the answer: the other one can quit now
            self.shown += 1
            if self.on_show is not None:
                self.on_show()

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        self._lock.unlock()
