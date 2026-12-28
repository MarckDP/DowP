"""Lado del lanzador: lanza "DowP --quick-worker", de uno en uno, y pinta cada descarga."""
import json
import os
import subprocess
import sys
import threading

from PySide6.QtCore import QCoreApplication, QMimeData, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QDrag, QIcon
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

from core.logger.logger_manager import logger

FROZEN = getattr(sys, "frozen", False)
MAX_ROWS = 4
translate = QCoreApplication.translate  # con este nombre lo encuentra lupdate


def worker_command() -> list:
    """El DowP que viaja con el lanzador, en su misma carpeta. Nunca busca otro instalado: usa
    ese o ninguno. Desde el código, el main.py del proyecto."""
    if FROZEN:
        folder = os.path.dirname(os.path.abspath(sys.executable))
        if sys.platform == "darwin":  # DowP.app/Contents/Helpers/DowP Quick.app/Contents/MacOS (ver control._exe)
            folder = os.path.abspath(os.path.join(folder, "..", "..", "..", "..", "MacOS"))
        dowp = os.path.join(folder, "DowP.exe" if os.name == "nt" else "DowP")
        if not os.path.isfile(dowp):
            raise FileNotFoundError(translate("Launcher", "Falta DowP junto al lanzador."))
        return [dowp, "--quick-worker"]
    app = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    venv = os.path.join(os.path.dirname(app), ".venv")
    python = os.path.join(venv, *(("Scripts", "python.exe") if os.name == "nt" else ("bin", "python")))
    return [python if os.path.isfile(python) else sys.executable, "-u", os.path.join(app, "main.py"), "--quick-worker"]


def _start(command, log_path, **options) -> subprocess.Popen:
    env, flags = dict(os.environ), 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW
    if FROZEN:
        # Que el hijo no cargue las librerías de este .exe en vez de las suyas.
        env = {k: v for k, v in env.items() if not k.startswith(("_PYI", "QT_", "QML"))}
        bundle = os.path.normcase(sys._MEIPASS)
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep)
                                      if not os.path.normcase(p).startswith(bundle))
        if os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetDllDirectoryW(None)
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "wb") as log:
        return subprocess.Popen(command, stderr=log, env=env, creationflags=flags, **options)


def start_worker(log_path: str) -> subprocess.Popen:
    return _start(worker_command(), log_path, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8")


def start_editors(log_path: str) -> None:
    """El DowP sin ventana que habla con los editores. Se cierra solo cuando nadie lo usa."""
    try:
        _start([*worker_command()[:-1], "--quick-editors"], log_path, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    except OSError as e:
        logger.error(f"No se pudo abrir el proceso de editores: {e}")


def start_dowp(log_path: str) -> None:
    if os.name == "nt":
        import ctypes  # Windows solo deja ponerse delante a quien reciba permiso del programa que se está usando
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    try:
        _start(worker_command()[:-1], log_path, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    except OSError as e:
        logger.error(f"No se pudo abrir DowP: {e}")


class Helper(QObject):
    """Vista previa del recorte, sonido y editor: un DowP sin descarga. Al detenerlo no avisa más."""
    event = Signal(dict)

    def __init__(self, request, log_path, parent=None):
        super().__init__(parent)
        self._request, self._log_path, self._proc, self._stopped = request, log_path, None, False

    def start(self):
        try:
            self._proc = start_worker(self._log_path)
            self._proc.stdin.write(json.dumps(self._request) + "\n")
            self._proc.stdin.flush()
        except OSError as e:
            self.event.emit({"event": "error", "message": str(e)})
            return
        threading.Thread(target=self._read, daemon=True).start()

    def send(self, order):
        """Una orden más para el proceso. Si ya murió, _read lo avisa."""
        try:
            self._proc.stdin.write(order + "\n")
            self._proc.stdin.flush()
        except (OSError, ValueError, AttributeError):
            pass

    def _read(self):
        last = ""
        for line in self._proc.stdout:
            try:
                data = json.loads(line)
            except ValueError:
                continue
            last = data["event"]
            self._emit(data)
        self._proc.wait()
        if last not in ("end", "error", "clips", "cancelled", "missing", "ready"):
            self._emit({"event": "error", "message": translate("Launcher", "DowP se cerró antes de terminar.")})

    def _emit(self, data):
        if not self._stopped:
            try:
                self.event.emit(data)
            except RuntimeError:
                pass  # el lanzador se está cerrando

    def stop(self):
        self._stopped = True
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.stdin.close()
            except OSError:
                pass


class Download(QObject):
    event = Signal(dict)
    ACTIVE = ("queued", "running", "cancelling")

    def __init__(self, request, log_path):
        super().__init__()
        self.request, self.log_path = request, log_path
        self.state, self.path, self._proc = "queued", "", None
        self.event.connect(self._on_event)

    def start(self):
        self.state = "running"
        try:
            self._proc = start_worker(self.log_path)
            self._proc.stdin.write(json.dumps(self.request) + "\n")
            self._proc.stdin.flush()
        except OSError as e:
            self.event.emit({"event": "error", "message": str(e)})
            return
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        finished = False
        for line in self._proc.stdout:
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if data["event"] == "missing" and self.state == "cancelling":
                data = {"event": "cancelled"}
            finished = finished or data["event"] in ("done", "error", "cancelled", "missing")
            self.event.emit(data)
        self._proc.wait()
        if not finished:
            self.event.emit({"event": "error", "message": translate("Launcher", "El proceso de descarga se cerró solo.")})

    def cancel(self):
        if self.state == "queued":
            self.event.emit({"event": "cancelled"})
        elif self.state == "running":
            self.state = "cancelling"
            try:
                self._proc.stdin.write("cancel\n")
                self._proc.stdin.flush()
            except OSError:
                pass  # ya terminó: su último evento viene en camino

    def _on_event(self, data):
        if data["event"] in ("done", "error", "cancelled"):
            self.state, self.path = data["event"], data.get("path", "")
        elif data["event"] == "missing":  # DowP aún no está listo: vuelve a la cola
            self.state = "queued"


class DownloadRow(QWidget):
    remove = Signal(object)

    def __init__(self, download, name, reveal):
        super().__init__(objectName="row")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)  # para el fondo al pasar el ratón
        self.download, self._reveal, self._full_title = download, reveal, download.request["url"]
        self.title, self.status = QLabel(), QLabel(name + " · " + translate("Launcher", "En cola"), objectName="hint")
        self._name = name
        self.bar = QProgressBar(textVisible=False)
        self.bar.setFixedHeight(4)
        self.button = QPushButton(translate("Launcher", "Cancelar"), objectName="hotkey")
        self.button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(self._on_click)
        self.folder = QPushButton(objectName="tool")
        self.folder.setToolTip(translate("Launcher", "Mostrar en su carpeta"))
        self.folder.setAccessibleName(translate("Launcher", "Mostrar en su carpeta"))
        self.folder.setFixedSize(26, 26)
        self.folder.setIconSize(QSize(16, 16))
        self.folder.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.folder.clicked.connect(self._show_folder)
        self.folder.hide()
        self._grab = None
        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addWidget(self.title)
        texts.addWidget(self.status)
        top = QHBoxLayout()
        top.addLayout(texts, 1)
        top.addWidget(self.folder)
        top.addWidget(self.button)
        box = QVBoxLayout(self)
        box.setContentsMargins(2, 3, 2, 3)
        box.setSpacing(4)
        box.addLayout(top)
        box.addWidget(self.bar)
        self._set_text(self.title, self._full_title)
        self._passing = QTimer(self, interval=10000)
        self._passing.timeout.connect(self._forget_note)
        download.event.connect(self._on_event)

    @staticmethod
    def _set_text(label, text):
        text = " ".join(text.split())
        label.setToolTip(text)
        label.setText(label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 285))

    def mark_started(self):
        self.bar.setRange(0, 0)
        self._set_text(self.status, self._name + " · " + translate("Launcher", "Analizando…"))

    def _on_event(self, d):
        kind, cancelling = d["event"], self.download.state == "cancelling"
        if kind == "start":
            self._set_text(self.title, d["title"])
        elif kind == "progress" and not cancelling:
            if d["percent"] is None:
                self.bar.setRange(0, 0)
            else:
                self.bar.setRange(0, 1000)
                self.bar.setValue(int(d["percent"] * 10))
            amount = "" if d["percent"] is None else f"{d['percent']:.0f} %"
            self._set_text(self.status, " · ".join(x for x in (translate("Launcher", d["part"]) if d["part"] else self._name, amount, d["speed"]) if x))
        elif kind == "missing":
            self.bar.setRange(0, 100)
            self.bar.setValue(0)
            self._set_text(self.status, self._name + " · " + translate("Launcher", "En cola"))
        elif kind in ("processing", "clipping") and not cancelling:
            self.bar.setRange(0, 0)
            self._set_text(self.status, self._name + " · " + (translate("Launcher", "Procesando…") if kind == "processing" else translate("Launcher", "Recortando…")))
        elif kind == "converting" and not cancelling:
            known = d["percent"] is not None
            self.bar.setRange(0, 1000 if known else 0)
            if known:
                self.bar.setValue(int(d["percent"] * 10))
            step = translate("Launcher", "Convirtiendo {} %").format(round(d["percent"])) if known else translate("Launcher", "Convirtiendo…")
            self._set_text(self.status, " · ".join(x for x in (self._name, step, d["speed"]) if x))
        elif kind in ("done", "error", "cancelled"):
            self.bar.hide()
            self.button.setEnabled(True)
            if kind == "done":
                self.folder.show()
                self.button.hide()
                self.setCursor(Qt.CursorShape.PointingHandCursor)
                self.setToolTip(translate("Launcher", "Clic para abrirlo, o arrástralo a tu editor"))
                self.setProperty("done", True)
                self.style().polish(self)
                self._set_text(self.title, os.path.basename(d["path"]))
                self._set_text(self.status, d.get("warning") or self._name)
            else:
                self._set_text(self.status, translate("Launcher", "Cancelada") if kind == "cancelled" else d["message"] or "Error")
                self.button.setText(translate("Launcher", "Quitar"))

    def note(self, text, passing=False):
        """passing: se borra a los diez segundos de estar a la vista."""
        self._set_text(self.status, f"{self._name} · {text}")
        self._passing.start() if passing else self._passing.stop()

    def _forget_note(self):
        if self.isVisible():
            self._passing.stop()
            self._set_text(self.status, self._name)

    def _on_click(self):
        if self.download.state in ("error", "cancelled"):
            self.remove.emit(self)
        else:
            self.button.setEnabled(False)
            self.bar.setRange(0, 0)
            self._set_text(self.status, translate("Launcher", "Cancelando…"))
            self.download.cancel()


    def actions(self) -> list:
        """[(texto, qué hacer)]: lo mismo que los botones de la fila, para el menú de acciones."""
        state = self.download.state
        if state == "done":
            return [(translate("Launcher", "Abrir"), self._open), (translate("Launcher", "Mostrar en su carpeta"), self._show_folder),
                    (translate("Launcher", "Quitar de la lista"), lambda: self.remove.emit(self))]
        if state in ("error", "cancelled"):
            return [(translate("Launcher", "Quitar"), self._on_click)]
        return [] if state == "cancelling" else [(translate("Launcher", "Cancelar"), self._on_click)]

    def _missing(self):
        if os.path.isfile(self.download.path):
            return False
        self._set_text(self.status, translate("Launcher", "El archivo ya no está ahí"))
        return True

    def _open(self):
        if not self._missing() and not QDesktopServices.openUrl(QUrl.fromLocalFile(self.download.path)):
            self._set_text(self.status, translate("Launcher", "Ningún programa abre este archivo"))

    def _show_folder(self):
        if not self._missing():
            self._reveal(self.download.path)

    def mousePressEvent(self, event):
        self._grab = event.position().toPoint() if event.button() == Qt.MouseButton.LeftButton else None

    def mouseReleaseEvent(self, event):
        grab, self._grab = self._grab, None
        if grab is not None and self.download.state == "done" and self.rect().contains(event.position().toPoint()):
            self._open()

    def mouseDoubleClickEvent(self, event):
        self._grab = None  # el primer clic ya lo abrió

    def mouseMoveEvent(self, event):
        if (self._grab is None or self.download.state != "done"
                or (event.position().toPoint() - self._grab).manhattanLength() < QApplication.startDragDistance()):
            return
        self._grab = None
        if self._missing():
            return
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(self.download.path)])
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.exec(Qt.DropAction.CopyAction)  # solo copiar: nadie debe llevarse el original


class DownloadList(QWidget):
    finished = Signal(object)
    missing = Signal()  # a DowP le faltan componentes
    folder_icon = QIcon()  # la pone la ventana, con el color del tema

    def __init__(self, reveal, log_dir):
        super().__init__()
        self._reveal, self._log_dir = reveal, log_dir
        self.rows, self._held = [], False
        self._box = QVBoxLayout(self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self._box.setSpacing(2)
        self.hide()

    def add(self, request, name) -> str:
        """Encola la descarga. Devuelve el motivo si no se puede."""
        active = [r for r in self.rows if r.download.state in Download.ACTIVE]
        if any(r.download.request == request for r in active):
            return translate("Launcher", "Eso ya se está descargando")
        if len(active) >= MAX_ROWS:
            return translate("Launcher", "Espera a que termine alguna descarga")
        while len(self.rows) >= MAX_ROWS:
            self._remove(next(r for r in self.rows if r not in active))
        row = DownloadRow(Download(request, os.path.join(self._log_dir, "descarga.log")), name, self._reveal)
        row.folder.setIcon(self.folder_icon)
        row.remove.connect(self._remove)
        row.download.event.connect(lambda d, r=row: self._on_event(d, r))
        self.rows.append(row)
        self._box.addWidget(row)
        self.show()
        self._start_next()
        return ""

    def hold(self, on):
        """En espera: se puede añadir a la cola, pero no empieza nada."""
        self._held = on
        if not on:
            self._start_next()

    def _on_event(self, d, row):
        url = row.download.request["url"]
        if d["event"] == "done":
            logger.info(f"{'Convertido' if row.download.request.get('file') else 'Descargado'}: {d['path']} ({url})")
        elif d["event"] == "error":
            logger.error(f"No se pudo terminar {url}: {d['message']}")
        elif d["event"] == "cancelled":
            logger.info(f"Cancelada: {url}")
        if d["event"] == "missing":
            self._held = True
            self.missing.emit()
        if d["event"] in ("done", "error", "cancelled"):
            self.finished.emit(row.download)
            self._start_next()

    def _start_next(self):
        # De una en una: dos descargas del mismo título a la vez elegirían el mismo nombre
        # de archivo, porque ninguna existe todavía cuando el motor lo comprueba.
        if self._held or any(r.download.state in ("running", "cancelling") for r in self.rows):
            return
        row = next((r for r in self.rows if r.download.state == "queued"), None)
        if row:
            row.mark_started()
            row.download.start()

    def _remove(self, row):
        self.rows.remove(row)
        self._box.removeWidget(row)
        row.hide()
        row.deleteLater()
        self.setVisible(bool(self.rows))
