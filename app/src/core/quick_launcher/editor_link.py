"""Los editores de DowP, compartidos con el lanzador por un canal local.

Lo sirve DowP mientras está abierto. Con DowP cerrado lo sirve "DowP --quick-editors", un proceso sin
ventana que lanza el lanzador y que se aparta en cuanto DowP se abre: los paneles de los editores
solo saben hablar con un puerto, y ese puerto es de uno.

Una línea JSON por mensaje.
  Al lanzador: {"editors": [{"id", "name", "icon", "state"}], "auto": bool}, donde state es 1 cerrado,
  2 abierto sin conectar, 3 conectado; {"say": texto}; {"sent": id, "ok": bool}
  Del lanzador: {"click": editor}, {"auto": bool}, {"send": ruta, "mode", "id"}
  De DowP al proceso sin ventana: {"release": true}
  De una descarga del lanzador: {"downloaded": true}
"""
import json
import os
import platform

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from core.logger.logger_manager import logger
from core.setup.editor_detection import is_editor_present, launch_editor, locate_editors
from core.utils.config_manager import get_config

translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate
LINK_NAME = os.environ.get("DOWP_EDITOR_LINK") or "com.dowp.app.editor_link"  # otro: para pruebas
NAMES = {"premiere": "Premiere Pro", "aftereffects": "After Effects", "photoshop": "Photoshop",
         "davinci": "DaVinci Resolve", "vegas": "VEGAS Pro"}
ICONS = {"premiere": "premiere pro.svg", "aftereffects": "after effects.svg", "photoshop": "photoshop.svg",
         "davinci": "davinci resolve.svg"}
SYSTEMS = {"Windows": tuple(NAMES), "Darwin": tuple(NAMES)[:4]}


class EditorLink(QObject):
    released = Signal()  # DowP se está abriendo y necesita el puerto
    downloaded = Signal()  # el lanzador apuntó una descarga en el historial
    emptied = Signal()   # no queda ningún lanzador al otro lado

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager, self._clients, self._last, self._vegas_icon = manager, {}, None, ""
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_connection)
        for signal in (manager.active_editor_changed, manager.process_status_changed, manager.auto_send_changed):
            signal.connect(lambda *_: self.push())

    def listen(self) -> bool:
        QLocalServer.removeServer(LINK_NAME)
        if self._server.listen(LINK_NAME):
            return True
        logger.warning(f"[Lanzador] No se pudo abrir el canal de editores: {self._server.errorString()}")
        return False

    def state(self) -> dict:
        integrations, running, active = get_config().get("integrations", {}), self.manager.process_status, self.manager.active_editor
        editors = [{"id": app, "name": NAMES[app], "icon": ICONS.get(app) or self._find_vegas_icon(),
                    "state": 3 if app == active else 2 if running.get(app) else 1}
                   for app in SYSTEMS.get(platform.system(), ("davinci",))
                   if is_editor_present(app, integrations, running, active)]
        return {"editors": editors, "auto": self.manager.is_auto_send_enabled}

    def _find_vegas_icon(self):
        if not self._vegas_icon:  # recorre el disco: una vez basta
            from core.setup.vegas_setup import get_vegas_version_icon
            self._vegas_icon = get_vegas_version_icon()
        return self._vegas_icon

    def push(self):
        if not self._clients:
            self._last = None
            return
        state = self.state()
        if state != self._last:
            self._last = state
            for client in self._clients:
                self._write(client, state)

    @staticmethod
    def _write(client, data):
        client.write((json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8"))
        client.flush()

    def _on_connection(self):
        while self._server.hasPendingConnections():
            client = self._server.nextPendingConnection()
            self._clients[client] = b""
            client.readyRead.connect(lambda c=client: self._on_data(c))
            client.disconnected.connect(lambda c=client: self._on_gone(c))
            self._write(client, self.state())
            self._on_data(client)  # quien solo deja un aviso puede haber escrito, y hasta salido, ya

    def _on_gone(self, client):
        if client in self._clients and client.bytesAvailable():
            self._on_data(client)
        self._clients.pop(client, None)
        try:
            client.deleteLater()
        except RuntimeError:
            return  # DowP se está cerrando y Qt ya lo destruyó
        if not self._clients:
            self.emptied.emit()

    def _on_data(self, client):
        *lines, rest = (self._clients.get(client, b"") + client.readAll().data()).split(b"\n")
        self._clients[client] = rest
        for line in lines:
            try:
                order = json.loads(line)
                self._obey(client, order if isinstance(order, dict) else {})
            except Exception as e:  # una orden mala no debe tumbar DowP
                logger.error(f"[Lanzador] Orden no atendida: {e}")

    def _obey(self, client, order):
        if order.get("release"):
            self.released.emit()
        elif order.get("downloaded"):
            self.downloaded.emit()
        elif "auto" in order:
            self.manager.set_auto_send(bool(order["auto"]))
        elif "click" in order:
            self._on_click(client, order["click"])
        elif "send" in order:
            path, editor = str(order["send"]), self.manager.active_editor
            ok = bool(editor and self.manager.is_auto_send_enabled and os.path.isfile(path)
                      and self.manager.process_raw_download(path, {"mode": order.get("mode")}))
            self._write(client, {"sent": order.get("id"), "ok": ok, "editor": NAMES.get(editor, "")})

    def _on_click(self, client, app):
        found = next((e for e in self.state()["editors"] if e["id"] == app), None)
        if not found:
            return
        if found["state"] == 3:
            self.manager.force_adobe_target(None)
        elif found["state"] == 2:
            if not self.manager.force_adobe_target(app):
                self._write(client, {"say": translate("Launcher", "Abre el panel de DowP en {} para conectarlo").format(found["name"])})
        else:
            path = get_config().get("integrations", {}).get(f"{app}_path", "")
            if not launch_editor(path):
                self._write(client, {"say": translate("Launcher", "No se pudo abrir {}").format(found["name"])})


def tell_downloaded() -> None:
    """Que DowP, si está abierto, muestre ya la descarga en su historial."""
    socket = QLocalSocket()
    socket.connectToServer(LINK_NAME)
    if socket.waitForConnected(200):
        socket.write(b'{"downloaded": true}\n')
        socket.waitForBytesWritten(500)
        socket.disconnectFromServer()


def ask_release(timeout_ms=3000) -> None:
    """DowP, al arrancar: si el proceso sin ventana tiene el puerto, que lo suelte. Se espera a que se vaya."""
    socket = QLocalSocket()
    socket.connectToServer(LINK_NAME)
    if socket.waitForConnected(200):
        socket.write(b'{"release": true}\n')
        socket.flush()
        if socket.state() != QLocalSocket.LocalSocketState.UnconnectedState and not socket.waitForDisconnected(timeout_ms):
            logger.warning("[Lanzador] El proceso de editores no soltó el puerto a tiempo.")


class _Locate(QThread):
    """Rutas que ya no existen: el programa se actualizó o se desinstaló."""
    located = Signal(dict)

    def __init__(self, lost, parent):
        super().__init__(parent)
        self._lost = lost

    def run(self):
        self.located.emit(locate_editors(self._lost))


def run_editors():
    """DowP --quick-editors: los editores sin la ventana de DowP. Vive lo que el lanzador quiera."""
    import sys
    os.environ["DOWP_NO_FILE_LOG"] = "1"
    from core.utils import config_manager
    config_manager.save_config = lambda config: None  # la configuración es de DowP: aquí solo se lee
    from core.quick_launcher.log import attach
    attach()
    from core.utils.i18n import load_language
    app = QCoreApplication(sys.argv[:1])
    load_language(app, get_config().get("language") or "es")

    probe = QLocalSocket()
    probe.connectToServer(LINK_NAME)
    if probe.waitForConnected(200):
        os._exit(0)  # ya lo sirve otro

    from core.services.editor_integration_manager import EditorIntegrationManager
    manager = EditorIntegrationManager()
    link = EditorLink(manager)

    def leave():
        if manager.active_editor == "vegas":
            manager.vegas_service.notify_linked(False)
        os._exit(0)  # al morir suelta el puerto en el acto; un cierre ordenado tarda segundos

    if not link.listen():
        leave()
    alone = QTimer(link, singleShot=True, interval=5000)
    alone.timeout.connect(leave)
    alone.start()
    link._server.newConnection.connect(alone.stop)
    link.emptied.connect(alone.start)
    link.released.connect(leave)
    manager.media_pushed_from_editor.connect(lambda *_: [link._write(c, {
        "say": translate("Launcher", "Abre DowP para recibir lo que envías desde el editor")}) for c in link._clients])

    integrations = get_config().setdefault("integrations", {})
    lost = {a: integrations.get(f"{a}_path", "") for a in NAMES if integrations.get(f"{a}_enabled")
            and not os.path.exists(integrations.get(f"{a}_path") or "?")}
    if lost:
        def located(paths):
            integrations.update({f"{a}_path": p for a, p in paths.items() if p})
            link.push()
        finder = _Locate(lost, link)
        finder.located.connect(located)
        finder.start()
    manager.start_all_services()
    app.exec()
    leave()
