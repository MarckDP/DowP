"""Los editores de DowP, compartidos con el lanzador por un canal local.

Lo sirve DowP mientras está abierto. Con DowP cerrado lo sirve "DowP --quick-editors", un proceso sin
ventana que lanza el lanzador y que se aparta en cuanto DowP se abre: los paneles de los editores
solo saben hablar con un puerto, y ese puerto es de uno.

Una línea JSON por mensaje.
  Al lanzador: {"editors": [{"id", "name", "icon", "state"}], "auto": bool}, donde state es 1 cerrado,
  2 abierto sin conectar, 3 conectado; {"say": texto}; {"sent": id, "ok": bool}
  "effects": 0 sin panel de Premiere, 1 con uno anterior a los efectos, 2 listo (aunque no esté conectado)
  Del lanzador: {"click": editor}, {"auto": bool}, {"send": ruta, "mode", "id"}, o con "own" un medio
  elegido a mano, que se envía aunque el envío automático esté apagado; con "span": [s, s], solo ese tramo, marcado
  sobre el archivo original; {"collect": colección, "path", "on": bool, "id"} lo pone o lo quita (ver media_groups.py),
  y se contesta {"collected": id, "ok": bool}
  {"effects": "list" | "count" | "apply", "kind", "name", "id"}: los efectos de Premiere, por su panel. Con "side"
  ("start", "end" o "both") es una transición, y con "alone" no cruza con el clip de al lado. Se contesta
  {"answer": id} con lo que devuelve extendscript.js, o con "error"
  "presets": si está el panel DowP Presets. {"effects": "targets" | "preset", "id", ...}: a ese panel (ver importer_premiere);
  "preset" lleva el proyecto temporal de presets.py: "path", "targets", "names", "title" y "sound" si es de audio
  {"effects": "curves"}: las propiedades con fotogramas clave bajo el cabezal; {"effects": "export", "path"}: la secuencia en un
  archivo, con "mark"; si se le da en "seen" y no ha cambiado nada, contesta "same". Y {"effects": "curve", "path", "carrier", "rows", "sequence", "title"} la pone ya cambiada (ver curves.py)
  De DowP al proceso sin ventana: {"release": true}
  De una descarga del lanzador: {"downloaded": true}
"""
import json
import os
import platform
import subprocess
import sys
import time

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from core.logger.logger_manager import logger
from core.setup.editor_detection import is_editor_present, launch_editor, locate_editors
from core.utils.config_manager import get_config
from core.utils.paths import get_cache_dir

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
        self._asked, self._asks = {}, 0  # número del pedido al panel -> (lanzador, el número que él le puso)
        self._adobe = getattr(manager, "adobe_service", None)
        if self._adobe:
            self._adobe.effects_answered.connect(self._on_effects)
            self._adobe.client_registered.connect(lambda *_: self.push())
            self._adobe.client_disconnected.connect(lambda *_: self.push())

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
        return {"editors": editors, "auto": self.manager.is_auto_send_enabled,
                "effects": self._adobe.effects_state() if self._adobe else 0,
                "presets": bool(self._adobe and self._adobe.has_presets())}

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
            if client.state() == QLocalSocket.LocalSocketState.UnconnectedState:
                self._on_gone(client)  # se fue antes de conectar su señal: nadie más avisará

    def watch_alone(self, timer):
        """`timer` corre solo mientras no haya nadie conectado."""
        self._server.newConnection.connect(lambda: timer.stop() if self._clients else None)
        self.emptied.connect(timer.start)

    def _on_gone(self, client):
        if client not in self._clients:
            return
        try:
            if client.bytesAvailable():
                self._on_data(client)
            client.deleteLater()
        except RuntimeError:
            return  # DowP se está cerrando y Qt ya lo destruyó
        finally:
            self._clients.pop(client, None)
            self._asked = {n: asked for n, asked in self._asked.items() if asked[0] is not client}
        if not self._clients:
            self.emptied.emit()

    def _on_data(self, client):
        if client not in self._clients:
            return  # ya se fue: volver a apuntarlo lo dejaría contado para siempre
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
        elif "effects" in order:
            self._asks += 1
            self._asked[self._asks] = (client, order.get("id"))
            if order["effects"] in ("targets", "preset", "curves", "curve"):
                request = {key: order[key] for key in ("path", "targets", "sound", "names", "title", "rows", "carrier", "sequence") if key in order}
                if not (self._adobe and self._adobe.ask_presets({**request, "number": self._asks, "do": order["effects"]})):
                    self._on_effects({"number": self._asks, "error": "panel"})
            elif not (self._adobe and self._adobe.ask_effects({"number": self._asks, "do": str(order["effects"]),
                                                             "kind": order.get("kind"), "name": order.get("name"), "side": order.get("side"),
                                                             "alone": bool(order.get("alone")), "path": order.get("path"), "seen": order.get("seen")})):
                self._on_effects({"number": self._asks, "error": "panel"})
        elif "collect" in order:
            from core.quick_launcher import media_groups
            try:
                ok = media_groups.change(str(order["collect"]), str(order["path"]), bool(order["on"]))
            except (OSError, ValueError, AttributeError) as e:
                logger.error(f"[Lanzador] No se pudo cambiar la colección: {e}")
                ok = False
            self._write(client, {"collected": order.get("id"), "ok": ok})
        elif "send" in order:
            path, editor = str(order["send"]), self.manager.active_editor
            if order.get("span"):
                start, end = map(float, order["span"])
                ok = bool(editor and os.path.isfile(path) and self.manager.send_subclips({
                    "filePath": path.replace("\\", "/"), "subclips": [{"name": str(order.get("name")), "in": start, "out": end}]}))
            elif order.get("own"):
                ok = bool(editor and os.path.isfile(path) and self.manager.send_own_media(path))
            else:
                ok = bool(editor and self.manager.is_auto_send_enabled and os.path.isfile(path)
                          and self.manager.process_raw_download(path, {"mode": order.get("mode")}))
            self._write(client, {"sent": order.get("id"), "ok": ok, "editor": NAMES.get(editor, ""),
                                 "rejected": bool(editor) and not ok and not order.get("span") and os.path.isfile(path) and self.manager.was_rejected()})

    def _on_effects(self, data):
        client, number = self._asked.pop(data.pop("number", None), (None, None))
        if data.get("detail"):
            logger.info(f"[Lanzador] Efectos de Premiere: {data.get('error') or 'aplicado'} ({data['detail']})")
        if client in self._clients:
            self._write(client, {**data, "answer": number})

    def _on_click(self, client, app):
        found = next((e for e in self.state()["editors"] if e["id"] == app), None)
        if not found:
            return
        if found["state"] == 3:
            self.manager.force_adobe_target(None)
        elif found["state"] == 2:
            if not self.manager.force_adobe_target(app):
                self._write(client, {"say": translate("Launcher", "DaVinci no deja conectar: activa su External scripting (desde la 21.1, solo en Studio)") if app == "davinci"
                                     else translate("Launcher", "Abre el panel de DowP en {} para conectarlo").format(found["name"])})
        else:
            path = get_config().get("integrations", {}).get(f"{app}_path", "")
            if not launch_editor(path):
                self._write(client, {"say": translate("Launcher", "No se pudo abrir {}").format(found["name"])})


def tell_downloaded() -> None:
    """Que DowP, si está abierto, muestre ya la descarga en su historial."""
    socket = QLocalSocket()
    socket.connectToServer(LINK_NAME)
    if socket.waitForConnected(200):
        socket.waitForReadyRead(1000)  # saluda al atender: si se va antes, el aviso puede perderse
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


def _pushed_path() -> str:
    return os.path.join(get_cache_dir(), "pushed_from_editor.jsonl")


def keep_pushed(items, app_id) -> None:
    """Lo enviado desde un editor cuando aún no hay ventana que lo reciba. Lo recoge take_pushed()."""
    try:
        with open(_pushed_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.time(), "app": app_id, "items": items}) + "\n")
    except OSError as e:
        logger.error(f"[Editores] No se pudo guardar lo enviado desde {app_id}: {e}")


def take_pushed(max_age=300) -> list:
    """[(elementos, editor)] pendientes, una sola vez. Lo viejo es de un arranque que falló: no se abre por sorpresa."""
    try:
        with open(_pushed_path(), encoding="utf-8") as f:
            lines = f.readlines()
        os.remove(_pushed_path())
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            d = json.loads(line)
            if 0 <= time.time() - d["at"] <= max_age:
                found.append((d["items"], d["app"]))
        except (ValueError, KeyError, TypeError):
            pass
    return found


def open_dowp() -> bool:
    """Desde el proceso sin ventana: abre DowP, que al arrancar le pide el puerto."""
    if getattr(sys, "frozen", False):
        command = [sys.executable]
    else:
        command = [sys.executable, os.path.abspath(sys.argv[0])]
    env = {k: v for k, v in os.environ.items() if k != "DOWP_NO_FILE_LOG" and not k.startswith("_PYI")}
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    try:
        subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
        return True
    except OSError as e:
        logger.error(f"[Editores] No se pudo abrir DowP: {e}")
        return False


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
    link.watch_alone(alone)
    link.released.connect(leave)
    opened_at = [-60.0]

    def on_pushed(items, app_id):
        keep_pushed(items, app_id)
        if time.monotonic() - opened_at[0] > 30 and open_dowp():  # si no, ya está arrancando
            opened_at[0] = time.monotonic()
    manager.media_pushed_from_editor.connect(on_pushed)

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
