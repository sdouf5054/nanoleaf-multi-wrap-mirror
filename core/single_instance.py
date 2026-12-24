"""Single running instance outside Windows, through a local socket.

SingleInstance.acquire() -> bool: False if another instance already runs.
show_requested is emitted in the first instance when another one is launched.
"""

import getpass

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

_NAME = f"nanoleaf-multi-wrap-mirror-{getpass.getuser()}"


class SingleInstance(QObject):
    show_requested = Signal()

    def __init__(self, name=_NAME, parent=None):
        super().__init__(parent)
        self._name = name
        self._server = None

    def acquire(self):
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if socket.waitForConnected(500):
            socket.disconnectFromServer()
            return False

        # listen() fails on a socket file left behind by a crash
        QLocalServer.removeServer(self._name)
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_connection)
        self._server.listen(self._name)
        return True

    def _on_connection(self):
        while self._server.hasPendingConnections():
            self._server.nextPendingConnection().deleteLater()
        self.show_requested.emit()
